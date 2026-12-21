# peer-review-metrics

Evidence collection and measurement of GitHub pull request reviews in the `piaddys` organization,
for the CMMI Level 3 Peer Review process area. The data is a **sample**: 10 repositories out of the
organization, collected from a fixed start date onwards. The period grows with every run, so
`docs/dashboard.html` shows everything collected so far and `reports/` holds one report per week.

## Run it

Requirements: Python 3.13 with `httpx` (already in `.venv/`), and a token that can read every repo
in the sample plus the organization's team membership. Locally that is the GitHub CLI
(`gh auth login`); `collect.py` reads `PEER_REVIEW_TOKEN`, `GH_TOKEN` or `GITHUB_TOKEN` first and
falls back to `gh auth token`.

```sh
# the weekly run: extend the period to now and rebuild every report
SINCE=$(.venv/bin/python -c "import json; print(json.load(open('raw/_meta/sample_manifest.json'))['cutoff_utc'])")
.venv/bin/python run.py --since "$SINCE"

.venv/bin/python run.py              # rebuild data/ and docs/ from the existing raw/, no collection
.venv/bin/python run.py --refresh    # archive raw/ to raw_archive/<UTC stamp>/ and start a new period
```

`run.py` prints one line per stage with its timing. It stops with a non-zero exit if a stage fails, or if a
stage's output is missing, empty or wasn't rewritten. Without `--since` or `--refresh`, collection is
skipped when `raw/` already holds a complete sample; `--since` always collects, because an
already-populated `raw/` is the normal state of a periodic run.

The pipeline is deterministic: the same `raw/` always produces byte-identical files in `data/` and
`docs/`. If you need to rebuild from scratch, delete `data/` and the generated files in `docs/`, then run
`run.py`. Do not delete `docs/recon.md`, because it is written by hand (see below).

## Scripts

| Script | Reads | Writes | What it does |
|---|---|---|---|
| `collect.py` | GitHub REST API | `raw/`, `logs/collect.log` | Fetches PR lists, PR details, reviews, timelines and comments for the sample repos. `--since UTC` fixes the window start so the period grows; `--days` keeps the old rolling window. `--teams` fetches org teams and members. The three list endpoints are refetched every run because they answer differently each time; a PR's own files are reused unless the list reports its `updated_at` has moved. |
| `normalize.py` | `raw/` | `data/prs.csv`, `data/reviews.csv`, `data/findings.csv` | Builds one row per PR, review and candidate finding. Applies the exclusion rules by writing an `excluded_reason` instead of dropping rows. |
| `metrics.py` | `data/*.csv` | `docs/metrics.md` | Computes the five metrics, overall and by repo and size bucket. Includes the PRs to verify by hand. |
| `dashboard.py` | `data/*.csv`, manifest | `docs/dashboard.html`, `docs/dashboard-tr.html` | Builds the self-contained offline dashboard. `--lang en` (default), `tr` or `all`; both languages come from one template and one data source. |
| `weekly.py` | `data/*.csv`, manifest | `reports/` | Cuts the collected period into one report per ISO week. `--only MONDAY` rebuilds a single week, `--from MONDAY` starts later than the default. Idempotent: an existing week rebuilds to the same bytes, so a missed week is filled in by the next run. |
| `internal_notes.py` | `data/*.csv`, `raw/` | `docs/internal-notes.md` | Internal commentary: change requests that did not hold, the largest PR, approve-and-merge timing, reviewer concentration. It isn't linked from the dashboard and isn't tracked in git. |
| `run.py` | — | — | Runs all of the above in order. |

The column definitions, exclusion rules and metric definitions are in each script's docstring.
They're also summarized in the dashboard footer.

`metrics.py` picks the PRs in its "Manual verification" section from the data (one rule per case,
rarest first, each from a different repo where possible) rather than naming them, because a window
that moves forward drops any PR named by hand. `PINNED` in that file still allows naming one; once
the window moves past it, it is reported as dropped instead of stopping the run.

## Folders

- **`raw/` is audit evidence. Do not edit it.** It holds GitHub API responses exactly as received, byte for
  byte. Each `X.json` has an `X.json.meta.json` sidecar with the request URL, HTTP status, fetch time and
  GitHub request id. `raw/_meta/` holds:
  - `inventory.tsv` and `repos.txt`: inputs; the list of all repos in the org.
  - `inventory.json`: the tier of every repo.
  - `sample_manifest.json`: the cutoff timestamp, the repo list, the PR count per repo and the total API calls. This makes the sample reproducible.
  - `checkpoints/`: one file per finished repo, used for resuming.
  - `teams.json` and `teams/`: team membership as of the fetch date. It isn't historical.

  To collect again, use `run.py --refresh`, which moves the old evidence to `raw_archive/` rather than
  overwriting it.
- **`data/`** holds the normalized CSVs. They're generated, so don't edit them.
- **`docs/`** holds the reports. `dashboard.html`, `dashboard-tr.html`, `metrics.md` and `internal-notes.md`
  are generated. `recon.md` is a hand-written reconnaissance report on the raw data. It records the state
  of the sample when it was written and isn't regenerated.
- **`reports/`** holds one folder per ISO week, each with both dashboards, the metric tables and the
  CSV rows behind that week, so a folder stands on its own as evidence. `history.csv` carries one row
  per week, and `index.md` lists them. All generated by `weekly.py`.
- **`logs/`** holds the collection log, with one line per repo and run.

## The weekly run

`.github/workflows/weekly.yml` does the above every Monday at 05:37 UTC and after any manual
**Run workflow**, then commits `data/`, `docs/`, `reports/`, the log and the manifest, and publishes
the dashboard through `publish.yml`.

**Two branches, and why.** The organization ruleset `docs-tooling-pr-reviewing` requires a pull
request on whatever branch is the default, and its bypass list is empty, so no automation can push
there. A scheduled workflow, meanwhile, fires only from the default branch. The two constraints
together mean the run cannot write where it starts:

- `setup` is the default branch. It carries the code and the two workflow files, and changes to it
  go through a pull request. The schedule fires from here.
- `dashboard` carries the generated output. The weekly run checks it out, works on it, commits to
  it and publishes it, and GitHub Pages serves it.

Both branches hold the same code. When the code changes, the pull request lands on `setup` and
`setup` is then merged into `dashboard`, which is where the run will pick it up.

A week means **the approvals submitted in it**, taken from `approved_at`. That field never changes
once written, so a past week always rebuilds identically. The collection window uses `updated_at`,
which only ever moves forward, so it cannot be used to reconstruct a week that has passed.

GitHub's scheduler is not trusted, three ways. `weekly.py` rebuilds every week it finds missing, so a
delayed or skipped cron run leaves no gap. A failure opens or comments on an issue, because GitHub
emails a scheduled failure only to whoever last edited the cron line. And one concurrency group stops
two runs overlapping.

Three things have to be set in the repository for it to run at all:

| What | Where | Why |
|---|---|---|
| `PEER_REVIEW_TOKEN` secret | Settings → Secrets and variables → Actions | The built-in `GITHUB_TOKEN` reads only this repository, while the collection reads ten others, and it is capped at 1,000 requests an hour against this repo when a run takes closer to 1,400. A fine-grained PAT or a GitHub App token needs, on the sample repos, **Metadata: read** (mandatory for any fine-grained token), **Pull requests: read** for the PR list, PR details, reviews and review comments, and **Issues: read** for `/issues/{n}/timeline` and `/issues/comments`, which are issue endpoints even though they serve pull requests. On the organization it needs **Members: read** for `/orgs/{org}/teams` and team membership. An organization owner has to approve it. Leaving Issues out is the easy mistake: everything works until the timeline fetch, which is where dismissals and review requests come from. |
| Default branch | Settings → General | A `schedule` trigger fires only from the default branch, so `weekly.yml` and `publish.yml` have to live there. They reach it through a pull request like any other change. |
| Pages source: GitHub Actions | Settings → Pages | `publish.yml` deploys the artifact; it does not publish a branch folder. |

`raw/` is cached between runs with `actions/cache`. It stays out of git, and `collect.py` reuses every
file already on disk, so a restored run costs around 50 API calls while collecting the whole period
from nothing costs about 2,800 today and more every week. GitHub drops a cache nothing touched for
7 days, which a weekly schedule sits right on the edge of, so a miss is survivable rather than fatal:
the run collects the period again and takes a few minutes longer. That is why the job's timeout is 90
minutes rather than a tight one.

Scheduled workflows in a public repository are disabled after 60 days without repository activity.
The weekly commit counts as activity, so this stays awake while it keeps succeeding; if it is paused
for two months, re-enable it on the Actions tab.
