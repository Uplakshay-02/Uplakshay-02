"""Render profile cards from GitHub's public contribution calendar and REST API."""
from collections import Counter
from datetime import date, datetime, timedelta
from html import escape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

USER = "Uplakshay-02"
API = "https://api.github.com/"
ASSETS = Path(__file__).resolve().parents[1] / "assets"
DAY = timedelta(days=1)


def fetch(url, headers):
    for attempt in range(3):
        try:
            with urlopen(Request(url, headers=headers), timeout=30) as response:
                return response.read()
        except HTTPError as error:
            if attempt == 2 or (error.code < 500 and error.code != 429):
                raise
        except (TimeoutError, URLError):
            if attempt == 2:
                raise
        time.sleep(2 ** attempt)


def api(route, **params):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "profile-activity"}
    if token := os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + token
    return json.loads(fetch(API + route + "?" + urlencode(params), headers))


class Calendar(HTMLParser):
    """Join each dated calendar cell to its accessible count via the tooltip ID."""
    def __init__(self):
        super().__init__()
        self.days = {}
        self.counts = {}
        self.tooltip = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "td" and "data-date" in attrs:
            self.days[attrs["id"]] = date.fromisoformat(attrs["data-date"])
        if tag == "tool-tip":
            self.tooltip = attrs.get("for")
            self.fragments = []

    def handle_data(self, data):
        if self.tooltip:
            self.fragments.append(data)

    def handle_endtag(self, tag):
        if tag == "tool-tip" and self.tooltip:
            match = re.match(r"(No|[\d,]+) contributions?\b", "".join(self.fragments).strip())
            if match:
                self.counts[self.tooltip] = int(match[1].replace(",", "")) if match[1] != "No" else 0
            self.tooltip = None


def contributions(first, today):
    counts = {}
    for year in range(first.year, today.year + 1):
        start = max(first, date(year, 1, 1))
        end = min(today, date(year, 12, 31))
        url = f"https://github.com/users/{USER}/contributions?from={start}&to={end}"
        parser = Calendar()
        parser.feed(fetch(url, {"Accept-Language": "en", "User-Agent": "profile-activity"}).decode())
        counts.update({day: parser.counts[key] for key, day in parser.days.items() if start <= day <= end})
    if len(counts) != (today - first).days + 1:
        raise ValueError("Incomplete contribution calendar. Keeping the previous cards.")
    return counts


def streak_lengths(counts, today):
    run = longest = 0
    for day in sorted(counts):
        run = run + 1 if counts[day] else 0
        longest = max(longest, run)
    # Keep yesterday's streak alive until today has ended.
    day = today if counts[today] else today - DAY
    current = 0
    while counts.get(day, 0):
        current += 1
        day -= DAY
    return current, longest


def repository_stats():
    repos = []
    page = 1
    while True:
        batch = api(f"users/{USER}/repos", type="owner", per_page=100, page=page)
        repos.extend(r for r in batch if not r["fork"] and not r["private"])
        if len(batch) < 100:
            break
        page += 1
    languages = Counter()
    for repo in repos:
        languages.update(api(f"repos/{repo['full_name']}/languages"))
    counts = []
    for kind in ("pr", "issue"):
        results = api("search/issues", q=f"author:{USER} type:{kind} is:public", per_page=1)
        if results.get("incomplete_results"):
            raise ValueError("Incomplete GitHub search result")
        counts.append(results["total_count"])
    return len(repos), sum(r["stargazers_count"] for r in repos), *counts, languages


# Embedded SVG images inherit the embedding page's preferred color scheme.
CARD_STYLE = """
<style>
  :root { --ink:#191825; --muted:#48465a; --accent:#622bb8; --rule:#c7c2d3; --track:#b9b1c8 }
  @media (prefers-color-scheme: dark) {
    :root { --ink:#faf9ff; --muted:#d5d4df; --accent:#cbaaff; --rule:#504959; --track:#645971 }
  }
  text { font-family:'Segoe UI', Ubuntu, sans-serif; font-variant-numeric:tabular-nums }
</style>
"""
INK, MUTED, VIOLET, LINE = "var(--ink)", "var(--muted)", "var(--accent)", "var(--rule)"
PALETTE = ["#9e74f5", "#25b7ab", "#ef9a58", "#6095e8", "#9198a2"]


def text(x, y, value, size=16, color=INK, weight=400, anchor="start"):
    return (f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" font-weight="{weight}" '
            f'text-anchor="{anchor}">{escape(str(value))}</text>')


def rect(x, y, w, h, fill, radius=0):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" fill="{fill}"/>'


def card(title, description, height, parts):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="860" height="{height}" '
            f'viewBox="0 0 860 {height}" role="img" aria-labelledby="t d">'
            f'<title id="t">{escape(title)}</title><desc id="d">{escape(description)}</desc>'
            + CARD_STYLE + "".join(parts) + '</svg>\n')


def date_range(start, end):
    if start == end:
        return f"{end:%d %b %Y}"
    if start.year != end.year:
        return f"{start:%d %b %Y} – {end:%d %b %Y}"
    if start.month != end.month:
        return f"{start:%d %b} – {end:%d %b %Y}"
    return f"{start:%d}–{end:%d %b %Y}"


def streak_card(counts, today):
    current, longest = streak_lengths(counts, today)
    total = sum(counts.values())
    current_end = today if counts[today] else today - DAY
    # On tied records show the most recent run that reached the record length.
    run = 0
    record_end = None
    for day in sorted(counts):
        run = run + 1 if counts[day] else 0
        if longest and run == longest:
            record_end = day
    record = date_range(record_end - (longest - 1) * DAY, record_end) if record_end else "—"
    active = date_range(current_end - (current - 1) * DAY, current_end) if current else "—"
    parts = [rect(0, 0, 860, 1, LINE), rect(285, 30, 1, 88, LINE), rect(574, 30, 1, 88, LINE)]
    # A perimeter of calendar ticks shows seven-day cycles around the current streak.
    for i in range(28):
        color = VIOLET if current and i < min(28, current) else "var(--track)"
        parts.append(f'<path d="M430 12v5" transform="rotate({360*i/28:.3f} 430 48)" stroke="{color}" stroke-width="2.4" stroke-linecap="round"/>')
    parts.extend([text(430, 61, str(current), 33, INK, 700, "middle"),
                  text(430, 108, "Current streak", 18, VIOLET, 700, "middle"),
                  text(430, 132, active, 14, MUTED, anchor="middle")])
    for x, value, label, period in [(143, total, "Total contributions", f"Since {min(counts):%b %Y}"),
                                    (717, longest, "Longest streak", record)]:
        parts.extend([text(x, 68, f"{value:,}", 34, VIOLET, 700, "middle"),
                      text(x, 99, label, 17, INK, 400, "middle"),
                      text(x, 125, period, 14, MUTED, anchor="middle")])
    return card("Contribution streaks", f"{total} contributions; current streak {current} days; longest streak {longest} days.", 151, parts)


def repos_card(stats):
    repos, stars, prs, issues, langs = stats
    entries = langs.most_common(4)
    total = sum(langs.values())
    other = total - sum(value for _, value in entries)
    if other:
        entries.append(("Other", other))
    height = 177
    parts = [rect(387, 16, 1, 150, LINE),
             text(22, 33, "Repository stats", 19, VIOLET, 600),
             text(417, 33, "Most-used languages", 19, VIOLET, 600)]
    metrics = [
        ("M4 3h13v14H4z M7 3v14 M9 7h5", "Public repos", repos),
        ("M10 2l2.5 5 5.5.8-4 3.9.9 5.6-4.9-2.6-5 2.6 1-5.6-4-3.9 5.5-.8z", "Stars earned", stars),
        ("M5 5v11 M12 4c3.5 0 4 2 4 5v6 M14 2l-2 2 2 2 M3 16a2 2 0 1 0 4 0a2 2 0 1 0-4 0 M14 16a2 2 0 1 0 4 0a2 2 0 1 0-4 0", "Pull requests", prs),
        ("M10 2a8 8 0 1 0 .01 0 M10 6v5 M10 13v1", "Issues opened", issues)]
    for i, (path, label, value) in enumerate(metrics):
        y = 66 + 32*i
        parts.extend([f'<path d="{path}" transform="translate(22 {y-14}) scale(.82)" stroke="{VIOLET}" fill="none" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"/>',
                      text(53, y, label, 16, INK, 600), text(360, y, f"{value:,}", 18, INK, 600, "end")])
    x = 417
    for i, (name, value) in enumerate(entries):
        width = 419 * value / total
        parts.append(rect(round(x, 3), 54, round(width, 3), 7, PALETTE[i]))
        x += width
        lx = 417 + (i % 2) * 218
        y = 96 + (i // 2) * 32
        # Give long language names their own tooltip while keeping the two columns compact.
        display = name if len(name) <= 12 else name[:11] + "…"
        parts.extend([f'<g><title>{escape(name)}</title>', rect(lx, y-10, 8, 8, PALETTE[i], 4),
                      text(lx+16, y, display, 15), text(lx+195, y, f"{value/total:.1%}", 14, MUTED, anchor="end"), '</g>'])
    if not entries:
        parts.append(text(417, 96, "No language data yet", 16, MUTED))
    return card("Repository statistics and languages", "Public, owned non-fork repositories. Languages measured by source bytes.", height, parts)


def main():
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    first = date.fromisoformat(api(f"users/{USER}")["created_at"][:10])
    counts = contributions(first, today)
    streaks = streak_card(counts, today)
    repos = repos_card(repository_stats())
    for name, svg in [("streaks", streaks), ("repositories", repos)]:
        (ASSETS / f"{name}.svg").write_text(svg, encoding="utf-8")
    print(f"Verified {len(counts)} calendar days through {today}, {sum(counts.values())} contributions.")


if __name__ == "__main__":
    main()
