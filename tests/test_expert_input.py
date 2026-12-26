"""Validation of the reviewed expert-input.json that the /expert-scan skill writes."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import expert_input
import simulate_points as sim

ROSTER = {
    "1": {"web_name": "Gabriel", "first_name": "Gabriel", "second_name": "Magalhães", "team_code": "3", "position": "Defender"},
    "2": {"web_name": "Haaland", "first_name": "Erling", "second_name": "Haaland", "team_code": "43", "position": "Forward"},
    "3": {"web_name": "Thomas", "first_name": "Alex", "second_name": "Thomas", "team_code": "3", "position": "Midfielder"},
    "4": {"web_name": "Thomas", "first_name": "Ben", "second_name": "Thomas", "team_code": "3", "position": "Midfielder"},
}
TEAMS = {"3": {"name": "Arsenal", "short_name": "ARS"}, "43": {"name": "Man City", "short_name": "MCI"}}
DEADLINE = datetime(2026, 12, 5, 11, 0, tzinfo=timezone.utc)
SOURCE = {"url": "https://www.example.com/team-news", "publisher": "Example Sport", "published": "2026-12-04",
          "quote": "He will be out for a few weeks."}
DOCUMENT = {
    "schema_version": 1, "season": "2026-2027", "gameweek": 12, "collected_at": "2026-12-04T18:00:00Z",
    "player_news": [{"player": "Gabriel", "club": "Arsenal", "status": "out",
                     "availability_by_gw": {"12": 0, "13": 0.25, "14": 1},
                     "summary": "Hamstring injury.", "sources": [SOURCE]}],
    "expert_picks": [{"type": "captain", "player": "Haaland", "club": "Man City", "note": "Home fixture.",
                      "sources": [SOURCE]}],
}


def resolve(row):
    return sim.resolve_player(row, ROSTER, TEAMS)[0]


class ExpertInputTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "expert-input.json"

    def load(self, document, gameweek=12):
        self.path.write_text(json.dumps(document), encoding="utf-8")
        return expert_input.load(self.path, "2026-2027", gameweek, resolve, DEADLINE)

    def test_valid_file_is_applied_with_resolved_ids_and_integer_weeks(self):
        expert = self.load(DOCUMENT)
        self.assertTrue(expert.applied)
        self.assertEqual(expert.sha256, expert_input.file_sha256(self.path))
        news = expert.news_by_pid["1"]
        self.assertEqual(news["availability_by_gw"], {12: 0.0, 13: 0.25, 14: 1.0})
        self.assertEqual([(p["type"], p["pid"]) for p in expert.picks], [("captain", "2")])
        self.assertEqual(expert.warnings, [])
        self.assertEqual(json.loads(json.dumps(expert.summary()))["news"][0]["availability_by_gw"], {"12": 0.0, "13": 0.25, "14": 1.0})

    def test_invalid_entries_are_rejected(self):
        def news(**changes):
            document = copy.deepcopy(DOCUMENT)
            document["player_news"][0].update(changes)
            return document

        def source(**changes):
            return news(sources=[{**SOURCE, **changes}])

        duplicate = copy.deepcopy(DOCUMENT)
        duplicate["player_news"].append(copy.deepcopy(duplicate["player_news"][0]))
        bad_pick = copy.deepcopy(DOCUMENT)
        bad_pick["expert_picks"][0]["type"] = "wildcard"
        cases = {
            "off-scale availability": news(availability_by_gw={"12": 0.3}),
            "boolean availability": news(availability_by_gw={"12": True}),
            "week before target": news(availability_by_gw={"11": 0}),
            "unknown player": news(player="Nobody"),
            "ambiguous player": news(player="Thomas"),
            "unknown club": news(club="Atlantis"),
            "unknown status": news(status="probably fine"),
            "no sources": news(sources=[]),
            "non-https source": source(url="http://www.example.com/news"),
            "script source": source(url="javascript:alert(1)"),
            "markup in summary": news(summary="<script>alert(1)</script>"),
            "markdown link in quote": source(quote="[click](https://example.com)"),
            "markup in publisher": source(publisher="<img src=x>"),
            "future source": source(published="2026-12-05"),
            "bad date": source(published="last Tuesday"),
            "duplicate player": duplicate,
            "bad pick type": bad_pick,
            "wrong schema": {**DOCUMENT, "schema_version": 2},
        }
        for label, document in cases.items():
            with self.subTest(label), self.assertRaises(ValueError):
                self.load(document)

    def test_other_gameweek_is_pinned_but_not_applied(self):
        stale = {**copy.deepcopy(DOCUMENT), "gameweek": 11}
        stale["player_news"][0]["player"] = "Nobody"  # Never validated once out of date.
        expert = self.load(stale)
        self.assertFalse(expert.applied)
        self.assertIsNotNone(expert.sha256)
        self.assertIn("GW11", expert.warnings[0])
        self.assertEqual(expert.news_by_pid, {})
        self.assertEqual(expert.summary()["news"], [])

    def test_missing_or_disabled_file_records_no_hash(self):
        for expert in (expert_input.load(self.path, "2026-2027", 12, resolve), expert_input.load(None, "2026-2027", 12, resolve)):
            with self.subTest(reason=expert.reason):
                self.assertFalse(expert.applied)
                self.assertIsNone(expert.sha256)

    def test_old_sources_warn_without_failing(self):
        expert = self.load({**DOCUMENT, "player_news": [{**DOCUMENT["player_news"][0],
                                                          "sources": [{**SOURCE, "published": "2026-11-01"}]}]})
        self.assertTrue(expert.applied)
        self.assertIn("out of date", expert.warnings[0])

    def test_schedule_applies_from_first_listed_week_and_carries_forward(self):
        schedule = {13: 0.0, 14: 0.5}
        self.assertEqual(expert_input.scheduled_value(schedule, 12, 1.0), 1.0)
        self.assertEqual(expert_input.scheduled_value(schedule, 13, 1.0), 0.0)
        self.assertEqual(expert_input.scheduled_value(schedule, 16, 1.0), 0.5)

    def test_default_path_sits_beside_the_team_file(self):
        args = type("Args", (), {"no_expert_input": False, "expert_input": None, "team": self.path.parent / "team.md"})
        self.assertEqual(expert_input.resolve_path(args), self.path)
        args.no_expert_input = True
        self.assertIsNone(expert_input.resolve_path(args))


class WatchlistTests(unittest.TestCase):
    """The watch list decides whom /expert-scan looks up, so omissions there become blind spots."""

    def setUp(self):
        def player(pid, name, points, **extra):
            return {"pid": pid, "name": name, "club": "Arsenal", "position": "MID", "total_points": points, "owned": False,
                    "availability": 1.0, "news": "", "fixtures": [{"gameweek": 12, "opponents": ["Leeds (H)"]}], **extra}

        self.transfers = {
            "season": "2026-2027", "gameweek": 12, "horizon": 3, "bank": 2.3, "free_transfers": 5,
            "players": [player("1", "Owned", 9, owned=True), *(player(str(10 + i), f"Target{i}", 30 - i) for i in range(7)),
                        player("20", "Bought", 2),
                        player("30", "Rare", 0, availability=0.0, news="Knee injury"),
                        # Already given a return by an expert file, but FPL still flags them.
                        player("31", "Popular", 1, local_availability=0.0, news="Suspended until 30 Dec")],
            "moves": [{"out": ["Owned"], "in": ["Bought"], "in_ids": ["20"], "net_gain": 1.5}],
        }
        self.transfers["single_moves"] = self.transfers["moves"]
        self.simulation = {"captain": "Owned", "vice_captain": "Other"}
        self.snapshots = {"30": {"selected_by_percent": "0.4"}, "31": {"selected_by_percent": "12.5"}}

    def lines(self, squad_gw=12, now=datetime(2026, 12, 5, 9, 30, tzinfo=timezone.utc)):
        return expert_input.watchlist(self.simulation, self.transfers, self.snapshots, squad_gw, DEADLINE, now)

    def test_lists_squad_targets_and_flagged_players_once_each(self):
        lines = self.lines()
        starts = [i for i, line in enumerate(lines) if line == ""]
        names = [[line[2:].split(" (")[0] for line in part if line.startswith("- ")]
                 for part in (lines[starts[0]:starts[1]], lines[starts[1]:starts[2]], lines[starts[2]:])]
        # Five targets per position plus anyone the packages buy; then flagged players by ownership.
        self.assertEqual(names, [["Owned"], ["Target0", "Target1", "Target2", "Target3", "Target4", "Bought"], ["Popular", "Rare"]])
        popular = next(line for line in lines if "Popular" in line)
        self.assertIn("FPL flag 0%", popular)
        self.assertIn("Suspended until 30 Dec", popular)

    def test_header_reports_time_left_and_an_out_of_date_squad(self):
        self.assertIn("1 h 30 min left", self.lines()[1])
        self.assertTrue(any("bank £2.3m, 5 free transfer(s)" in line for line in self.lines()))
        stale = "\n".join(self.lines(squad_gw=7, now=datetime(2026, 12, 5, 11, 1, tzinfo=timezone.utc)))
        self.assertIn("ALREADY PASSED", stale)
        self.assertIn("SQUAD MAY BE OUT OF DATE: the team file is for GW7, not GW12", stale)

    def test_squad_gameweek_is_read_from_the_team_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "team.md"
            path.write_text("Snapshot for Gameweek 9.\n\nGameweek: 17  \nBank: £2.3m  \n", encoding="utf-8")
            self.assertEqual(expert_input.squad_gameweek(path), 17)
            path.write_text("Bank: £2.3m\n", encoding="utf-8")
            self.assertIsNone(expert_input.squad_gameweek(path))


if __name__ == "__main__":
    unittest.main()
