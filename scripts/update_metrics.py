#!/usr/bin/env python3
"""Fetch GitHub repository traffic & stats and persist historical metrics beyond GitHub's 14-day window.

Stdlib-only so it runs cleanly in GitHub Actions without pip installs.

    GITHUB_TOKEN=<pat-with-admin-read> python3 scripts/update_metrics.py \
        --repo cineglobe/hermes-gemini-live --out-dir _metrics
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

API_BASE = "https://api.github.com"


def _gh_get(path: str, token: str) -> Any:
    req = urllib.request.Request(
        f"{API_BASE}{path}",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "hermes-gemini-live-metrics",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"GitHub API {path} returned HTTP {exc.code}: {body}") from None


def _day_key(ts: str) -> str:
    return str(ts or "")[:10]


def load_history(path: Path) -> dict[str, Any]:
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("days"), dict):
                return data
        except (OSError, ValueError):
            pass
    return {"repo": "", "updated_at": "", "latest": {}, "referrers": [], "days": {}}


def merge_metrics(
    history: dict[str, Any],
    *,
    repo: str,
    repo_info: dict[str, Any],
    clones_payload: dict[str, Any],
    views_payload: dict[str, Any],
    referrers: list[dict[str, Any]],
    now_utc: dt.datetime,
) -> dict[str, Any]:
    days: dict[str, dict[str, int]] = dict(history.get("days") or {})

    def _slot(day: str) -> dict[str, int]:
        row = days.get(day)
        if not isinstance(row, dict):
            row = {"clones": 0, "unique_cloners": 0, "views": 0, "unique_visitors": 0}
            days[day] = row
        return row

    for entry in clones_payload.get("clones") or []:
        day = _day_key(entry.get("timestamp", ""))
        if not day:
            continue
        row = _slot(day)
        row["clones"] = max(int(row.get("clones", 0)), int(entry.get("count", 0)))
        row["unique_cloners"] = max(int(row.get("unique_cloners", 0)), int(entry.get("uniques", 0)))

    for entry in views_payload.get("views") or []:
        day = _day_key(entry.get("timestamp", ""))
        if not day:
            continue
        row = _slot(day)
        row["views"] = max(int(row.get("views", 0)), int(entry.get("count", 0)))
        row["unique_visitors"] = max(int(row.get("unique_visitors", 0)), int(entry.get("uniques", 0)))

    today = now_utc.strftime("%Y-%m-%d")
    today_row = _slot(today)
    today_row["stars"] = int(repo_info.get("stargazers_count", 0))
    today_row["forks"] = int(repo_info.get("forks_count", 0))
    today_row["open_issues"] = int(repo_info.get("open_issues_count", 0))

    sorted_days = dict(sorted(days.items()))

    return {
        "repo": repo,
        "updated_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "latest": {
            "stars": int(repo_info.get("stargazers_count", 0)),
            "forks": int(repo_info.get("forks_count", 0)),
            "watchers": int(repo_info.get("subscribers_count", 0)),
            "open_issues": int(repo_info.get("open_issues_count", 0)),
            "rolling_14d_clones": int(clones_payload.get("count", 0)),
            "rolling_14d_unique_cloners": int(clones_payload.get("uniques", 0)),
            "rolling_14d_views": int(views_payload.get("count", 0)),
            "rolling_14d_unique_visitors": int(views_payload.get("uniques", 0)),
        },
        "referrers": [
            {
                "referrer": str(r.get("referrer", "")),
                "count": int(r.get("count", 0)),
                "uniques": int(r.get("uniques", 0)),
            }
            for r in (referrers or [])
            if isinstance(r, dict) and r.get("referrer")
        ],
        "days": sorted_days,
    }


def render_svg(days: dict[str, dict[str, int]], repo: str) -> str:
    items = list(days.items())[-30:]
    w, h = 760, 250
    pl, pr, pt, pb = 42, 16, 34, 38
    cw, ch = w - pl - pr, h - pt - pb
    max_y = max([10] + [int(r.get("clones", 0)) for _, r in items])
    # Round max_y up to a clean tick step
    step_y = 10 if max_y <= 50 else 25 if max_y <= 150 else 50
    max_y = ((max_y + step_y - 1) // step_y) * step_y

    def ypos(v: int) -> float:
        return pt + ch - (v / max_y) * ch

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">',
        "<style>",
        "  .bg { fill: #0d1117; stroke: #30363d; }",
        "  .title { font: 600 13px -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; fill: #e6edf3; }",
        "  .label { font: 10px ui-monospace, SFMono-Regular, Menlo, monospace; fill: #8b949e; }",
        "  .val { font: 600 9.5px ui-monospace, SFMono-Regular, Menlo, monospace; fill: #e6edf3; }",
        "  .grid { stroke: #21262d; stroke-width: 1; stroke-dasharray: 3 3; }",
        "  .axis { stroke: #30363d; stroke-width: 1; }",
        "  @media (prefers-color-scheme: light) {",
        "    .bg { fill: #ffffff; stroke: #d0d7de; }",
        "    .title { fill: #1f2328; }",
        "    .label { fill: #656d76; }",
        "    .val { fill: #1f2328; }",
        "    .grid { stroke: #eaeef2; }",
        "    .axis { stroke: #d0d7de; }",
        "  }",
        "</style>",
        f'<rect class="bg" x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="8" />',
        f'<text class="title" x="{pl}" y="22">Daily Git Clones — {repo} (last {len(items)} days)</text>',
        f'<rect x="{w - 220}" y="12" width="10" height="10" rx="2" fill="#2f81f7" />',
        f'<text class="label" x="{w - 205}" y="21">Unique cloners</text>',
        f'<rect x="{w - 110}" y="12" width="10" height="10" rx="2" fill="#3fb950" fill-opacity="0.38" />',
        f'<text class="label" x="{w - 95}" y="21">Total clones</text>',
    ]

    for tick in range(0, max_y + 1, step_y):
        y = ypos(tick)
        cls = "axis" if tick == 0 else "grid"
        lines.append(f'<line class="{cls}" x1="{pl}" x2="{w - pr}" y1="{y:.1f}" y2="{y:.1f}" />')
        lines.append(f'<text class="label" x="{pl - 8}" y="{y + 3.5:.1f}" text-anchor="end">{tick}</text>')

    n = max(1, len(items))
    col = cw / n
    bw = max(8.0, min(28.0, col * 0.62))
    label_every = 1 if n <= 10 else 2 if n <= 20 else 3

    for i, (day, row) in enumerate(items):
        total = int(row.get("clones", 0))
        uniq = int(row.get("unique_cloners", 0))
        cx = pl + col * i + col / 2
        x = cx - bw / 2
        y_tot = ypos(total)
        y_uniq = ypos(uniq)
        h_tot = max(0.0, ypos(0) - y_tot)
        h_uniq = max(0.0, ypos(0) - y_uniq)
        if h_tot > 0:
            lines.append(
                f'<rect x="{x:.1f}" y="{y_tot:.1f}" width="{bw:.1f}" height="{h_tot:.1f}" '
                f'rx="2.5" fill="#3fb950" fill-opacity="0.38" />'
            )
        if h_uniq > 0:
            lines.append(
                f'<rect x="{x:.1f}" y="{y_uniq:.1f}" width="{bw:.1f}" height="{h_uniq:.1f}" '
                f'rx="2.5" fill="#2f81f7" />'
            )
        if i % label_every == 0 or i == n - 1:
            short = day[5:]
            lines.append(f'<text class="label" x="{cx:.1f}" y="{h - 14}" text-anchor="middle">{short}</text>')
        if total > 0 and (i == n - 1 or total == max(int(r.get("clones", 0)) for _, r in items)):
            lines.append(f'<text class="val" x="{cx:.1f}" y="{y_tot - 4:.1f}" text-anchor="middle">{uniq}/{total}</text>')

    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def render_readme(history: dict[str, Any]) -> str:
    days: dict[str, dict[str, int]] = history.get("days") or {}
    latest = history.get("latest") or {}
    referrers = history.get("referrers") or []
    repo = history.get("repo") or ""

    total_clones = sum(int(r.get("clones", 0)) for r in days.values())
    sum_daily_unique_cloners = sum(int(r.get("unique_cloners", 0)) for r in days.values())
    total_views = sum(int(r.get("views", 0)) for r in days.values())
    sum_daily_unique_visitors = sum(int(r.get("unique_visitors", 0)) for r in days.values())
    dates = list(days.keys())
    since = dates[0] if dates else "n/a"

    peak_day, peak_uniq, peak_tot = "", 0, 0
    for d, r in days.items():
        u, c = int(r.get("unique_cloners", 0)), int(r.get("clones", 0))
        if (u, c) > (peak_uniq, peak_tot):
            peak_day, peak_uniq, peak_tot = d, u, c

    out = [
        f"# Traffic & Install Metrics — `{repo}`",
        "",
        f"Auto-updated daily by GitHub Actions (preserving history past GitHub's 14-day retention limit).  ",
        f"Last updated: `{history.get('updated_at', '')}` · Tracking since: `{since}` ({len(dates)} days)",
        "",
        "![Daily Git Clones](./clones-chart.svg)",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
        f"| Tracked total clones (since {since}) | **{total_clones}** |",
        f"| Sum of daily unique cloners (since {since}) | **{sum_daily_unique_cloners}** |",
        f"| Rolling 14-day unique cloners (GitHub deduped) | **{latest.get('rolling_14d_unique_cloners', 0)}** ({latest.get('rolling_14d_clones', 0)} clones) |",
        f"| Peak day | **{peak_uniq} unique / {peak_tot} clones** ({peak_day or 'n/a'}) |",
        f"| Tracked page views (since {since}) | **{total_views}** ({sum_daily_unique_visitors} daily unique) |",
        f"| Rolling 14-day unique visitors | **{latest.get('rolling_14d_unique_visitors', 0)}** ({latest.get('rolling_14d_views', 0)} views) |",
        f"| Stars / Forks / Open issues | **{latest.get('stars', 0)}** / **{latest.get('forks', 0)}** / **{latest.get('open_issues', 0)}** |",
        "",
    ]

    if referrers:
        out += [
            "## Top Referrers (14d)",
            "",
            "| Referrer | Views | Unique |",
            "| --- | ---: | ---: |",
        ]
        for ref in referrers:
            out.append(f"| {ref['referrer']} | {ref['count']} | {ref['uniques']} |")
        out.append("")

    out += [
        "## Recent Daily History",
        "",
        "| Date | Clones | Unique Cloners | Views | Unique Visitors | Stars | Forks |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for day in reversed(dates[-30:]):
        r = days[day]
        stars = r.get("stars", "")
        forks = r.get("forks", "")
        out.append(
            f"| {day} | {r.get('clones', 0)} | {r.get('unique_cloners', 0)} | "
            f"{r.get('views', 0)} | {r.get('unique_visitors', 0)} | {stars} | {forks} |"
        )
    out += [
        "",
        "Raw data: [`history.json`](./history.json) · [`daily.csv`](./daily.csv)",
        "",
    ]
    return "\n".join(out)


def write_outputs(out_dir: Path, history: dict[str, Any]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "history.json").write_text(json.dumps(history, indent=2) + "\n", encoding="utf-8")

    csv_path = out_dir / "daily.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["date", "clones", "unique_cloners", "views", "unique_visitors", "stars", "forks", "open_issues"])
        for day, r in (history.get("days") or {}).items():
            writer.writerow([
                day,
                r.get("clones", 0),
                r.get("unique_cloners", 0),
                r.get("views", 0),
                r.get("unique_visitors", 0),
                r.get("stars", ""),
                r.get("forks", ""),
                r.get("open_issues", ""),
            ])

    (out_dir / "clones-chart.svg").write_text(
        render_svg(history.get("days") or {}, history.get("repo") or ""),
        encoding="utf-8",
    )
    (out_dir / "README.md").write_text(render_readme(history), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Update persisted GitHub traffic & repo metrics.")
    parser.add_argument("--repo", required=True, help="owner/name, e.g. cineglobe/hermes-gemini-live")
    parser.add_argument("--out-dir", required=True, help="Output directory (e.g. checked-out metrics branch)")
    args = parser.parse_args()

    token = (os.environ.get("TRAFFIC_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    if not token:
        print(
            "Error: TRAFFIC_TOKEN (or GITHUB_TOKEN) is required. Add a fine-grained PAT with "
            "'Administration: Read' on this repository as the TRAFFIC_TOKEN Actions secret.",
            file=sys.stderr,
        )
        return 1

    out_dir = Path(args.out_dir)
    history = load_history(out_dir / "history.json")
    now_utc = dt.datetime.now(dt.timezone.utc)

    repo_info = _gh_get(f"/repos/{args.repo}", token)
    clones = _gh_get(f"/repos/{args.repo}/traffic/clones", token)
    views = _gh_get(f"/repos/{args.repo}/traffic/views", token)
    referrers = _gh_get(f"/repos/{args.repo}/traffic/popular/referrers", token)

    updated = merge_metrics(
        history,
        repo=args.repo,
        repo_info=repo_info,
        clones_payload=clones,
        views_payload=views,
        referrers=referrers,
        now_utc=now_utc,
    )
    write_outputs(out_dir, updated)
    print(
        f"Updated metrics for {args.repo}: {len(updated['days'])} days tracked, "
        f"14d clones={updated['latest']['rolling_14d_clones']} "
        f"({updated['latest']['rolling_14d_unique_cloners']} unique)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
