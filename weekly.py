#!/usr/bin/env python3
"""Build one report per ISO week and keep every week under reports/.

  python weekly.py                     every week from --from to the end of the collection
  python weekly.py --only 2026-11-09   rebuild just that week
  python weekly.py --from 2026-11-16   start at that Monday instead of the default

Each week gets reports/<monday>/ holding dashboard.html, dashboard-tr.html, metrics.md and
the three CSVs narrowed to that week, so a folder stands on its own as evidence without
the reader needing the rest of the repository. reports/history.csv carries one row per
week so trends survive even though the live panel only shows the current period, and
reports/index.md lists the weeks with their headline numbers.

A week means the approvals submitted in it (`approved_at`), not the PRs touched in it.
approved_at never changes once written, so every past week rebuilds to the same bytes;
`updated_at`, which the collection window uses, only ever moves forward and could not be
used to reconstruct a week that has passed.

A week that has finished is written once and then left alone. Its own CSV rows do not
change, but the page carries collection-wide context (the Sonar comment total, the time
collection last ran), so rebuilding it every week would rewrite every past report with no
change to that week's measurements. An appraiser reading a report dated November should
not find it modified in December, and the git history should show a week changing only
when that week changed. Pass --force to rebuild anyway, after changing the report format.

A week still running is rebuilt on every run until it closes, and a week missing from
reports/ is built whenever it is noticed, so a cron run that GitHub delays or skips leaves
no gap.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import statistics as st
from datetime import datetime, timedelta, timezone
from pathlib import Path

import dashboard as D
import metrics as M

ROOT = Path(__file__).resolve().parent
REPORTS = ROOT / "reports"
HISTORY = REPORTS / "history.csv"
INDEX = REPORTS / "index.md"
FIRST_WEEK = "2026-11-02"
GENERATED = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

HISTORY_COLUMNS = [
    "week_starting", "complete", "measured_prs", "repos", "median_rounds", "one_round_prs",
    "comment_free_approvals", "comment_free_pct", "median_hours_to_approval",
    "prs_over_24h", "findings", "kloc", "findings_per_kloc", "generated_utc",
]


def monday_of(d: datetime) -> datetime:
    return d - timedelta(days=d.weekday())


def weeks_between(first: str, last_day: datetime) -> list[str]:
    d = datetime.strptime(first, "%Y-%m-%d")
    end = monday_of(last_day)
    out = []
    while d <= end:
        out.append(d.strftime("%Y-%m-%d"))
        d += timedelta(days=7)
    return out


def twins_of(prs: list[dict]) -> dict:
    """(repo, kept PR) -> [test-copy numbers], from the duplicate_of exclusion reason."""
    out: dict = {}
    for r in prs:
        m = re.fullmatch(r"duplicate_of:(\d+)", r["excluded_reason"])
        if m:
            out.setdefault((r["repo"], int(m.group(1))), []).append(int(r["number"]))
    return out


def write_rows(path: Path, columns: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        # restval keeps a history file written by an older version readable after a new
        # column appears, instead of failing the run on the missing key.
        w = csv.DictWriter(f, fieldnames=columns, restval="")
        w.writeheader()
        w.writerows(rows)


def slice_csvs(out_dir: Path, measured: set, prs: list[dict]) -> None:
    """The three CSVs narrowed to this week's measured PRs, both copies of a pair included."""
    twins = twins_of(prs)
    numbers = set(measured)
    for key in measured:
        numbers.update((key[0], n) for n in twins.get(key, []))

    def dump(name: str, keep):
        rows = list(csv.DictReader(open(M.DATA / name, encoding="utf-8")))
        write_rows(out_dir / name, list(rows[0].keys()), [r for r in rows if keep(r)])

    dump("prs.csv", lambda r: (r["repo"], int(r["number"])) in numbers)
    dump("reviews.csv", lambda r: (r["repo"], int(r["number"])) in numbers)
    dump("findings.csv", lambda r: (r["repo"], int(r["counted_on"])) in measured)


def build_week(monday: str, collected_through: datetime) -> dict | None:
    """Write reports/<monday>/ and return its history row, or None when nothing was approved.

    `complete` says whether collection reached the end of the week. A week still running
    reports fewer PRs than it will finally hold, and reading its rate as if it were final
    is the easiest mistake to make with this file, so the column is not optional.
    """
    # Look before writing. The Monday run lands at 05:37 UTC, before the working day in
    # Istanbul, so the week it opens holds no approval yet; creating its folder here would
    # commit an empty report every Monday and fill it in a week later. The folder appears
    # when the week has something in it.
    M.WINDOW = M.week_bounds(monday)
    prs, findings, kept, rows, unapproved, per_pr, rules = M.load()
    if not rows:
        print(f"  {monday}: no approval yet, no folder written")
        return None

    out_dir = REPORTS / monday
    out_dir.mkdir(parents=True, exist_ok=True)
    # metrics.py writes its own tables and sets M.WINDOW, which the dashboard then reuses,
    # so both halves of a week's report are guaranteed to describe the same population.
    M.main(["--week", monday, "--out", str(out_dir / "metrics.md")])

    D.WEEK = monday
    D.OUTPUTS["en"] = out_dir / "dashboard.html"
    D.OUTPUTS["tr"] = out_dir / "dashboard-tr.html"
    data = D.build()
    for lang in ("en", "tr"):
        D.render(lang, data)

    slice_csvs(out_dir, {(r["repo"], r["number"]) for r in rows}, prs)

    hours = [r["hours"] for r in rows]
    kloc = sum(r["size"] for r in rows) / 1000
    total_findings = sum(r["findings"] for r in rows)
    cf = sum(r["comment_free"] for r in rows)
    week_end = datetime.strptime(monday, "%Y-%m-%d") + timedelta(days=7)
    return {
        "week_starting": monday,
        "complete": str(collected_through >= week_end).lower(),
        "measured_prs": len(rows),
        "repos": len({r["repo"] for r in rows}),
        "median_rounds": f"{float(st.median(r['rounds'] for r in rows)):.1f}",
        "one_round_prs": sum(r["rounds"] == 1 for r in rows),
        "comment_free_approvals": cf,
        "comment_free_pct": f"{100 * cf / len(rows):.1f}",
        "median_hours_to_approval": f"{st.median(hours):.1f}",
        "prs_over_24h": sum(h > 24 for h in hours),
        "findings": total_findings,
        "kloc": f"{kloc:.1f}",
        "findings_per_kloc": f"{total_findings / kloc:.2f}" if kloc else "",
        "generated_utc": GENERATED,
    }


def write_index(history: list[dict]) -> None:
    lines = ["# Weekly peer review reports", "",
             "One folder per ISO week, each holding the dashboard in both languages, the metric",
             "tables, and the CSV rows behind them. A week counts the approvals submitted in it.",
             "A week marked *still running* had not finished when collection ran, so its counts",
             "are lower than they will finally be; `complete` in `history.csv` carries the same",
             "flag. Generated by `weekly.py`; do not edit by hand.", "",
             M.table(["Week starting", "PRs", "Median rounds", "Comment-free", "Median hours",
                      "Findings", "Report"],
                     [[h["week_starting"] + ("" if h.get("complete") == "true"
                                             else " (still running)"),
                       h["measured_prs"], h["median_rounds"],
                       f'{h["comment_free_approvals"]} ({h["comment_free_pct"]}%)',
                       h["median_hours_to_approval"], h["findings"],
                       f'[dashboard]({h["week_starting"]}/dashboard.html) · '
                       f'[tr]({h["week_starting"]}/dashboard-tr.html) · '
                       f'[metrics]({h["week_starting"]}/metrics.md)']
                      for h in history], text_cols=1),
             ""]
    INDEX.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="first", default=FIRST_WEEK, metavar="MONDAY",
                    help=f"first week to build (default {FIRST_WEEK})")
    ap.add_argument("--only", metavar="MONDAY", help="build just this one week")
    ap.add_argument("--force", action="store_true",
                    help="rebuild weeks that have already finished, which are otherwise left "
                         "alone. Use after changing what a report contains.")
    args = ap.parse_args()

    manifest = json.loads((ROOT / "raw" / "_meta" / "sample_manifest.json").read_text())
    end = max(v["completed_utc"] for v in manifest["per_repo"].values())
    end_dt = datetime.strptime(end, "%Y-%m-%dT%H:%M:%SZ")

    todo = [args.only] if args.only else weeks_between(args.first, end_dt)

    # Read the history first: it says which weeks had already finished when they were
    # built, which is what decides whether to leave a folder alone.
    existing = {}
    if HISTORY.exists():
        existing = {r["week_starting"]: r for r in csv.DictReader(open(HISTORY, encoding="utf-8"))}

    def settled(monday: str) -> bool:
        return (not args.force
                and existing.get(monday, {}).get("complete") == "true"
                and (REPORTS / monday / "dashboard.html").exists())

    build = [m for m in todo if not settled(m)]
    print(f"collection runs to {end}; {len(todo)} week(s) in range, "
          f"{len(todo) - len(build)} already finished and left alone, building {len(build)}")

    for monday in build:
        row = build_week(monday, end_dt)
        if row:
            existing[monday] = row
    history = [existing[k] for k in sorted(existing)]
    write_rows(HISTORY, HISTORY_COLUMNS, history)
    write_index(history)
    print(f"wrote reports/history.csv and reports/index.md: {len(history)} week(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
