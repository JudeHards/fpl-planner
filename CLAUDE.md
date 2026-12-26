# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A local Fantasy Premier League planner: it projects points for the squad in `current-team.md`, screens one-, two- and three-transfer packages, and compiles one report. Pure Python 3.10+ standard library: no dependencies, no network calls at runtime. Only the `/expert-scan` skill reads the web, and it hands the scripts a file. Nothing here ever submits transfers to FPL. Keep it that way.

## Commands

```sh
python3 build_report.py                                  # rerun both analyses, then write reports/fpl-report.{html,md}
python3 build_report.py --from-json                      # recompile from saved JSONs (fails if they are stale)
python3 build_report.py --bank 1.5 --free-transfers 2    # what-if; otherwise read from current-team.md
python3 build_report.py --no-expert-input                # ignore expert-input.json, to see what it changed
python3 expert_input.py --watchlist                      # who /expert-scan should look up, from the saved JSONs
python3 expert_input.py --check                          # validate expert-input.json against the local data
python3 simulate_points.py --gameweek 11                 # one-GW Monte Carlo for the current squad
python3 find_transfers.py --json-output transfer-results.json

python3 -m unittest discover -s tests -v                 # full suite (~1s)
python3 -m unittest tests.test_find_transfers.TransferRulesTests.test_budget_is_exact_and_prices_are_millions
```

Run tests from the repo root: `tests/` has no `__init__.py`, and `test_find_transfers.py` imports the scripts directly, relying on the root being on `sys.path`.

Refreshing data for a new gameweek (the usual "Refresh GW<n>" commit):

```sh
git submodule update --remote --merge FPL-Core-Insights
python3 build_report.py
git add FPL-Core-Insights simulation-results.json transfer-results.json reports/ current-team.md expert-input.json
```

The `/expert-scan` skill (`.claude/skills/expert-scan/SKILL.md`) does the first two steps and adds this week's team news and expert picks. It does not commit.

## Architecture

Three top-level scripts in a pipeline, plus one optional input. Each is also importable.

- **`simulate_points.py`** is the core model and shared library. `load_data` reads the submodule CSVs. `fit_players` matches team rows to player IDs and fits minutes/per-90 rates. `fit_team_strength` fits attack/defence from match xG. `simulate` runs fixture-level Poisson Monte Carlo with shared goal events, so clean sheets stay correlated between teammates and opponents. A separate pilot run picks the XI and captain before the reported trials.
- **`find_transfers.py`** does `import simulate_points as sim` and reuses its loading and fitting. It then replaces Monte Carlo with a deterministic analytic approximation (`project_player`, `expected_week`, exact autosub enumeration) over a multi-week horizon (default 3). `search_moves` does branch-and-bound over packages; `undominated` prunes the candidate pool. Money is handled as integer tenths of £1m (`money_units`) for exact budget checks.
- **`build_report.py`** runs the other two as **subprocesses**, loads their JSON outputs, runs `validate_inputs`, and builds one document model (`make_document`). It renders that model twice: self-contained HTML (no external fonts, CSS or JS; tests enforce this) and GitHub Markdown.
- **`expert_input.py`** validates the optional `expert-input.json`: reviewed team news and expert picks written by `/expert-scan`. Both models load it with `expert_input.load`. Its schedule replaces the local flag per gameweek (`Player.availability_in`); expert picks only reach the report. `simulate_points` imports this module, so it imports the other scripts inside functions.

### Provenance contract (easy to break)

Both analysis JSONs record `team_sha256` (the hash of `current-team.md`), `data_revision` (the submodule's git HEAD), `expert_input` (the expert file's hash and what was applied), `season`, `gameweek` and the training window. `build_report.validate_inputs` refuses to combine outputs that disagree with each other, with the current team file or expert file, or with the checked-out data commit. Consequences:

- **Any edit to `current-team.md` or `expert-input.json`, even whitespace, invalidates the saved JSONs.** Rerun `build_report.py` without `--from-json` afterwards.
- If you add a field to either output that the report depends on, add it to both writers and to `validate_inputs` where it matters.

### `current-team.md` is an input file, not just notes

`simulate_points.read_team` parses the first Markdown table with `Player` and `Club` columns and requires exactly 15 rows. Names are matched accent-insensitively within the club to disambiguate duplicates (e.g. Thomas, Palmer). `Price` is the provisional selling price used by `find_transfers`. `Opponent`/`Venue` are only cross-checked against the CSV fixtures. `find_transfers.team_settings` reads the `Bank: £Xm` and `Free transfers: N` lines. Keep that format when updating the squad after a gameweek.

### Data (`FPL-Core-Insights/` submodule)

This is the upstream `olbauday/FPL-Core-Insights` repo, pinned by commit. **Never put project code in it.** The model reads `data/<season>/`:

- `gameweek_summaries.csv`: `is_next` chooses the default target gameweek.
- `By Tournament/Premier League/GW<n>/`: per-GW `matches.csv`, `player_gameweek_stats.csv`, `players.csv` and `fixtures.csv`.
- `playerstats.csv`: cumulative snapshots, used only for availability and news.

Deliberate modelling rules to preserve when editing `load_data`/`fit_players`:

- Use only the Premier League tournament view; reading "By Gameweek" too would double-count matches.
- Drop any history at or after the target deadline.
- Skip multi-fixture GW rows from training.
- Never sum `playerstats.csv` totals as match data.

### Versioned outputs

`simulation-results.json`, `transfer-results.json` and `reports/` are committed on purpose so findings can be reviewed. Regenerate them rather than hand-editing. Fixed seeds (`--seed 42`) make reruns reproducible.

## Conventions

- Scoring constants follow the official PL scoring guide linked in `simulate_points.py`'s docstring. Update the "checked on" date if you change them.
- The README documents the model's assumptions and limitations in user-facing terms. Keep it in step when behaviour changes.
