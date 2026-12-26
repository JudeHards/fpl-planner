#!/usr/bin/env python3
"""Load and validate expert-input.json: reviewed team news and expert picks.

Run: python3 expert_input.py --watchlist   # who to look up before the deadline
     python3 expert_input.py --check       # validate the file once it is written

The /expert-scan Claude Code skill writes expert-input.json from public team news
and expert articles; nothing here fetches anything. The file is an optional,
versioned input like current-team.md. Its availability schedule replaces the
local fitness flag in both models from the first gameweek it lists, and later
gameweeks carry its last value forward. Expert picks never change a projection:
the report only compares them with the model.

The file must target the same season and gameweek as the analysis. A file for
another gameweek is ignored with a warning rather than half-applied; a file for
the right gameweek with any invalid entry is an error, so it can be corrected.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

FILENAME = "expert-input.json"
SCHEMA_VERSION = 1
# The same steps FPL uses for chance_of_playing_next_round, so an expert value
# means exactly what a local flag of that size would mean.
AVAILABILITY_SCALE = (0.0, 0.25, 0.5, 0.75, 1.0)
STATUSES = ("out", "suspended", "doubt", "fit")
PICK_TYPES = ("captain", "transfer_in", "transfer_out")
LAST_GAMEWEEK = 38
STALE_AFTER = timedelta(days=14)
MAX_TEXT = 400
TARGETS_PER_POSITION = 5
FLAGGED_LIMIT = 15


@dataclass
class ExpertInput:
    path: str | None
    sha256: str | None
    applied: bool
    reason: str
    season: str | None = None
    gameweek: int | None = None
    collected_at: str | None = None
    news: list[dict] = field(default_factory=list)
    picks: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def news_by_pid(self):
        return {item["pid"]: item for item in self.news} if self.applied else {}

    def summary(self):
        """The provenance record both analysis JSONs store; the report reads it."""
        return {"path": self.path, "sha256": self.sha256, "applied": self.applied, "reason": self.reason,
                "season": self.season, "gameweek": self.gameweek, "collected_at": self.collected_at,
                "news": self.news if self.applied else [], "picks": self.picks if self.applied else []}


def scheduled_value(schedule, gameweek, default):
    """Apply a schedule from its first listed gameweek, carrying its last value forward."""
    listed = [week for week in schedule if week <= gameweek]
    return schedule[max(listed)] if listed else default


def file_sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path is not None and path.exists() else None


def add_arguments(parser):
    parser.add_argument("--expert-input", type=Path,
                        help=f"Reviewed expert news JSON (default: {FILENAME} beside the --team file, if present)")
    parser.add_argument("--no-expert-input", action="store_true", help="Ignore any expert input file")


def resolve_path(args):
    """None when disabled. The default sits beside the team file, so fixtures stay isolated."""
    if args.no_expert_input:
        return None
    return args.expert_input or args.team.parent / FILENAME


def disabled():
    return ExpertInput(None, None, False, "Expert input disabled with --no-expert-input.")


def _text(entry, key, where, required=True):
    value = entry.get(key)
    if value is None and not required:
        return ""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: '{key}' must be non-empty text")
    if len(value) > MAX_TEXT:
        raise ValueError(f"{where}: '{key}' is longer than {MAX_TEXT} characters")
    # Text copied from web pages is shown in both reports: keep it plain.
    if key != "url" and re.search(r"[<>`]|\]\(", value):
        raise ValueError(f"{where}: '{key}' must be plain text, without <, >, backticks or Markdown links")
    return " ".join(value.split())


def _sources(entry, where, collected, deadline, warnings):
    sources = entry.get("sources")
    if not isinstance(sources, list) or not sources:
        raise ValueError(f"{where}: at least one source is required")
    result = []
    for j, source in enumerate(sources):
        place = f"{where}.sources[{j}]"
        if not isinstance(source, dict):
            raise ValueError(f"{place}: must be an object")
        url = _text(source, "url", place)
        if not re.fullmatch(r"https://[^\s<>\"'`]+", url):
            raise ValueError(f"{place}: url must be a single https:// address")
        try:
            published = date.fromisoformat(_text(source, "published", place))
        except ValueError as exc:
            raise ValueError(f"{place}: published must be a YYYY-MM-DD date") from exc
        if published > collected.date():
            raise ValueError(f"{place}: published {published} is after collected_at")
        if deadline and published < (deadline - STALE_AFTER).date():
            warnings.append(f"Expert source for {entry.get('player')} was published {published}, more than "
                            f"{STALE_AFTER.days} days before the deadline; it may be out of date.")
        result.append({"url": url, "publisher": _text(source, "publisher", place),
                       "published": published.isoformat(), "quote": _text(source, "quote", place, required=False)})
    return result


def _schedule(entry, where, gameweek):
    raw = entry.get("availability_by_gw")
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"{where}: availability_by_gw must map gameweeks to availability")
    schedule = {}
    for key, value in raw.items():
        if not re.fullmatch(r"\d+", str(key)) or not gameweek <= int(key) <= LAST_GAMEWEEK:
            raise ValueError(f"{where}: gameweek {key!r} must be between GW{gameweek} and GW{LAST_GAMEWEEK}")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or float(value) not in AVAILABILITY_SCALE:
            raise ValueError(f"{where}: GW{key} availability {value!r} must be one of 0, 0.25, 0.5, 0.75 or 1")
        schedule[int(key)] = float(value)
    return dict(sorted(schedule.items()))


def load(path, season, gameweek, resolve, deadline=None):
    """Validate the file against the analysis target.

    `resolve` maps {"Player": name, "Club": club} to a player ID, raising
    ValueError when the name is unknown or ambiguous within that club. It is
    simulate_points.resolve_player bound to the loaded roster, so expert names
    match exactly as squad names do.
    """
    if path is None:
        return disabled()
    if not path.exists():
        return ExpertInput(path.name, None, False, f"No {path.name} found; projections use local availability flags only.")
    sha = file_sha256(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path.name} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"{path.name} must be a JSON object with schema_version {SCHEMA_VERSION}")
    file_season, file_gw = data.get("season"), data.get("gameweek")
    if file_season != season or file_gw != gameweek:
        reason = (f"{path.name} is for {file_season} GW{file_gw}, but the analysis targets {season} GW{gameweek}; "
                  "it was not applied. Run /expert-scan for this gameweek.")
        return ExpertInput(path.name, sha, False, reason, file_season, file_gw, data.get("collected_at"), warnings=[reason])
    try:
        collected = datetime.fromisoformat(_text(data, "collected_at", path.name).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{path.name}: collected_at must be an ISO 8601 timestamp") from exc
    collected = collected if collected.tzinfo else collected.replace(tzinfo=timezone.utc)
    warnings = []
    if deadline and collected > deadline:
        warnings.append(f"Expert input was collected after the GW{gameweek} deadline; treat it as a retrospective view.")
    news, seen = [], set()
    entries = data.get("player_news", [])
    if not isinstance(entries, list):
        raise ValueError(f"{path.name}: player_news must be a list")
    for i, entry in enumerate(entries):
        where = f"{path.name} player_news[{i}]"
        if not isinstance(entry, dict):
            raise ValueError(f"{where}: must be an object")
        player, club = _text(entry, "player", where), _text(entry, "club", where)
        try:
            pid = resolve({"Player": player, "Club": club})
        except ValueError as exc:
            raise ValueError(f"{where}: {exc}") from exc
        if pid in seen:
            raise ValueError(f"{where}: {player} appears twice; combine the sources into one entry")
        seen.add(pid)
        status = entry.get("status")
        if status not in STATUSES:
            raise ValueError(f"{where}: status must be one of {', '.join(STATUSES)}")
        news.append({"pid": pid, "player": player, "club": club, "status": status,
                     "availability_by_gw": _schedule(entry, where, gameweek),
                     "summary": _text(entry, "summary", where),
                     "sources": _sources(entry, where, collected, deadline, warnings)})
    picks, seen = [], set()
    entries = data.get("expert_picks", [])
    if not isinstance(entries, list):
        raise ValueError(f"{path.name}: expert_picks must be a list")
    for i, entry in enumerate(entries):
        where = f"{path.name} expert_picks[{i}]"
        if not isinstance(entry, dict):
            raise ValueError(f"{where}: must be an object")
        if entry.get("type") not in PICK_TYPES:
            raise ValueError(f"{where}: type must be one of {', '.join(PICK_TYPES)}")
        player, club = _text(entry, "player", where), _text(entry, "club", where)
        try:
            pid = resolve({"Player": player, "Club": club})
        except ValueError as exc:
            raise ValueError(f"{where}: {exc}") from exc
        if (entry["type"], pid) in seen:
            raise ValueError(f"{where}: repeated {entry['type']} pick for {player}; combine the sources into one entry")
        seen.add((entry["type"], pid))
        picks.append({"type": entry["type"], "pid": pid, "player": player, "club": club,
                      "note": _text(entry, "note", where, required=False),
                      "sources": _sources(entry, where, collected, deadline, warnings)})
    return ExpertInput(path.name, sha, True, f"Applied {path.name} collected {collected.isoformat()}.",
                       season, gameweek, collected.isoformat(), news, picks, list(dict.fromkeys(warnings)))


def squad_gameweek(team_path):
    """The team file's "Gameweek: N" line says when the squad was last read from FPL."""
    match = re.search(r"^\s*Gameweek\s*:\s*(\d+)\s*$", team_path.read_text(encoding="utf-8"), re.MULTILINE | re.IGNORECASE)
    return int(match.group(1)) if match else None


def flags_updated(data):
    """When the data submodule last changed, which dates FPL's flags. None without Git."""
    try:
        result = subprocess.run(["git", "-C", str(data.parent), "log", "-1", "--format=%cI"],
                                capture_output=True, text=True, check=True)
        return datetime.fromisoformat(result.stdout.strip()).astimezone(timezone.utc)
    except (OSError, subprocess.CalledProcessError, ValueError):
        return None


def watchlist(simulation, transfers, snapshots, squad_gw, deadline, now, updated=None):
    """Lines naming who to look up: the squad, the model's targets, then popular flagged players.

    Flagged players matter because a local flag is held for the whole horizon, so
    someone banned for one match looks unavailable for all of it.
    """
    gw, players = transfers["gameweek"], transfers["players"]
    packages = [m for key in ("single_moves", "pair_moves", "triple_moves") for m in transfers.get(key, [])]
    bought = {pid for m in packages for pid in m["in_ids"]}
    targets, counts = [], {}
    for p in sorted(players, key=lambda p: (-p["total_points"], p["pid"])):
        if p["owned"]:
            continue
        counts[p["position"]] = counts.get(p["position"], 0) + 1
        if counts[p["position"]] <= TARGETS_PER_POSITION or p["pid"] in bought:
            targets.append(p)
    listed = {p["pid"] for p in targets}

    def flag(p):
        return p.get("local_availability", p["availability"])

    def owned_by(p):
        try:
            return float(snapshots.get(p["pid"], {}).get("selected_by_percent") or 0)
        except ValueError:
            return 0.0

    def line(p, *extra):
        fixtures = "; ".join(f"GW{f['gameweek']} {', '.join(f['opponents']) or 'blank'}" for f in p["fixtures"])
        parts = [f"- {p['name']} ({p['club']}, {p['position']}): FPL flag {flag(p):.0%}", fixtures, *extra]
        return " | ".join(parts + ([p["news"]] if p.get("news") else []))

    lines = [f"Now {now:%Y-%m-%dT%H:%M:%SZ}. Target: {transfers['season']} GW{gw}, horizon GW{gw}-{gw + transfers['horizon'] - 1}."]
    if deadline:
        minutes = int((deadline - now).total_seconds() // 60)
        lines.append(f"Deadline {deadline:%a %d %b %Y %H:%M} UTC: " + (f"{minutes // 60} h {minutes % 60} min left." if minutes >= 0
                     else "ALREADY PASSED. Refresh the data submodule before scanning."))
    if updated:
        lines.append(f"FPL flags are as of {updated:%a %d %b %Y %H:%M} UTC.")
    if squad_gw == gw:
        lines.append(f"Squad file is for GW{gw}: bank £{transfers['bank']:.1f}m, {transfers['free_transfers']} free transfer(s).")
    else:
        lines.append(f"SQUAD MAY BE OUT OF DATE: the team file is for GW{squad_gw or '?'}, not GW{gw}. Confirm it before scanning.")
    basis = "With the current expert input" if (transfers.get("expert_input") or {}).get("applied") else "Without expert news"
    lines.append(f"{basis} the model captains {simulation['captain']} (vice {simulation['vice_captain']}).")
    if transfers["moves"]:
        best = transfers["moves"][0]
        lines.append(f"{basis} the leading package is {', '.join(best['out'])} -> {', '.join(best['in'])} ({best['net_gain']:+.2f}).")
    lines += ["", "Squad:"] + [line(p) for p in players if p["owned"]]
    lines += ["", f"Model targets (top {TARGETS_PER_POSITION} per position, and anyone bought in a top package):"]
    lines += [line(p, *(["in a top package"] if p["pid"] in bought else [])) for p in targets]
    flagged = sorted((p for p in players if not p["owned"] and p["pid"] not in listed and flag(p) < 1),
                     key=lambda p: (-owned_by(p), p["pid"]))
    lines += ["", f"Other flagged players, most owned first ({min(len(flagged), FLAGGED_LIMIT)} of {len(flagged)}):"]
    return lines + [line(p, f"owned by {owned_by(p):.1f}%") for p in flagged[:FLAGGED_LIMIT]]


def print_watchlist(args, path):
    import build_report  # Imported here: both modules import this one.
    import simulate_points as sim

    _, gw, summary, _, _, _, snapshots, *_ = sim.load_data(args)
    simulation, transfers = (json.loads((sim.ROOT / name).read_text(encoding="utf-8"))
                             for name in ("simulation-results.json", "transfer-results.json"))
    # A baseline built with --no-expert-input is a valid start even when an old expert file exists.
    pinned = path if (transfers.get("expert_input") or {}).get("sha256") else None
    build_report.validate_inputs(simulation, transfers, args.team, args.data, pinned)
    if transfers["gameweek"] != gw:
        raise ValueError(f"saved results are for GW{transfers['gameweek']}, but the next gameweek is GW{gw}")
    print("\n".join(watchlist(simulation, transfers, snapshots, squad_gameweek(args.team),
                              sim.timestamp(summary.get("deadline_time")), datetime.now(timezone.utc), flags_updated(args.data))))


def main(argv=None):
    import simulate_points as sim  # Imported here: simulate_points imports this module.

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="Validate the file against the local data (the default action)")
    parser.add_argument("--watchlist", action="store_true", help="List the players worth looking up, from the saved analysis JSONs")
    parser.add_argument("--team", type=Path, default=sim.ROOT / "current-team.md")
    parser.add_argument("--data", type=Path, default=sim.ROOT / "FPL-Core-Insights" / "data")
    parser.add_argument("--season")
    parser.add_argument("--gameweek", type=int)
    parser.add_argument("--lookback", type=int, default=8)
    add_arguments(parser)
    args = parser.parse_args(argv)
    path = resolve_path(args)
    if args.watchlist:
        try:
            print_watchlist(args, path)
        except (OSError, ValueError, KeyError) as exc:
            print(f"Error: {exc}\nRun python3 build_report.py --no-expert-input first.", file=sys.stderr)
            return 2
        return 0
    try:
        season, gw, summary, teams, roster, *_ = sim.load_data(args)
        expert = load(path, season, gw, lambda row: sim.resolve_player(row, roster, teams)[0],
                      sim.timestamp(summary.get("deadline_time")))
    except (OSError, ValueError, KeyError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(expert.reason)
    for item in expert.news:
        weeks = ", ".join(f"GW{week} {value:.0%}" for week, value in item["availability_by_gw"].items())
        print(f"- {item['player']} ({item['club']}, id {item['pid']}): {item['status']}; {weeks}; {len(item['sources'])} source(s)")
    for pick in expert.picks:
        print(f"- {pick['type']}: {pick['player']} ({pick['club']}, id {pick['pid']}); {len(pick['sources'])} source(s)")
    for note in expert.warnings:
        print("Warning: " + note)
    return 0 if expert.applied else 1


if __name__ == "__main__":
    sys.exit(main())
