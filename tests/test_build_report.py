"""Check that reports combine matching inputs and display CSV text safely."""
from __future__ import annotations

import hashlib
from html.parser import HTMLParser
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_report


class RenderedHTML(HTMLParser):
    """Inspect actual HTML elements, rather than escaped source substrings."""

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.elements = []
        self.text = []
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.text.append(data)


class InputValidationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.team_path = Path(directory.name) / "current-team.md"
        self.team_path.write_text("# Current team\n\nPlayer Example\n", encoding="utf-8")
        self.metadata = {
            "season": "2026-2027",
            "gameweek": 6,
            "team_sha256": hashlib.sha256(self.team_path.read_bytes()).hexdigest(),
            "data_revision": "a" * 40,
        }

    def test_matching_metadata_is_accepted(self):
        build_report.validate_inputs(dict(self.metadata), dict(self.metadata), self.team_path)

    def test_season_or_gameweek_mismatch_is_rejected(self):
        for key, wrong_value in (("season", "2025-2026"), ("gameweek", 7)):
            with self.subTest(key=key):
                transfers = {**self.metadata, key: wrong_value}
                with self.assertRaisesRegex(ValueError, key):
                    build_report.validate_inputs(self.metadata, transfers, self.team_path)

    def test_stale_or_missing_team_hash_in_either_output_is_rejected(self):
        for label in ("Simulation", "Transfers"):
            for missing in (False, True):
                with self.subTest(output=label, missing=missing):
                    simulation, transfers = dict(self.metadata), dict(self.metadata)
                    invalid = simulation if label == "Simulation" else transfers
                    if missing:
                        invalid.pop("team_sha256")
                    else:
                        invalid["team_sha256"] = "b" * 64
                    with self.assertRaisesRegex(ValueError, label + " JSON does not match"):
                        build_report.validate_inputs(simulation, transfers, self.team_path)

    def test_different_training_windows_are_rejected(self):
        for key, first, second in (("training_gameweeks", [1, 2, 3, 4, 5], [3, 4, 5]),
                                    ("training_matches", 50, 30)):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                build_report.validate_inputs({**self.metadata, key: first},
                                             {**self.metadata, key: second}, self.team_path)

    def test_changing_team_file_invalidates_matching_saved_outputs(self):
        self.team_path.write_text("# Current team\n\nReplacement Player\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "current team file"):
            build_report.validate_inputs(self.metadata, self.metadata, self.team_path)

    def test_different_data_revisions_are_rejected(self):
        transfers = {**self.metadata, "data_revision": "b" * 40}
        with self.assertRaisesRegex(ValueError, "different data revisions"):
            build_report.validate_inputs(self.metadata, transfers, self.team_path)

    def test_matching_saved_outputs_must_match_checked_out_data_revision(self):
        # Fake Git's answer: this test must not depend on the real data checkout.
        data_path = self.team_path.parent / "data" / "2026-2027"
        for revision, should_accept in (("a" * 40, True), ("c" * 40, False)):
            with self.subTest(revision=revision), patch(
                "build_report.subprocess.run",
                return_value=subprocess.CompletedProcess([], 0, revision + "\n", ""),
            ):
                if should_accept:
                    build_report.validate_inputs(self.metadata, self.metadata, self.team_path, data_path)
                else:
                    with self.assertRaisesRegex(ValueError, "checked-out data revision"):
                        build_report.validate_inputs(self.metadata, self.metadata, self.team_path, data_path)

    def test_expert_input_is_pinned_like_the_team_file(self):
        expert_path = self.team_path.parent / "expert-input.json"
        expert_path.write_text('{"schema_version": 1}', encoding="utf-8")
        pinned = {**self.metadata, "expert_input": {"sha256": hashlib.sha256(expert_path.read_bytes()).hexdigest()}}
        build_report.validate_inputs(pinned, pinned, self.team_path, expert_path=expert_path)
        cases = {
            "unpinned outputs with a file present": (self.metadata, self.metadata, expert_path),
            "one output pinned differently": (pinned, {**pinned, "expert_input": {"sha256": "b" * 64}}, expert_path),
            "pinned outputs but input disabled": (pinned, pinned, None),
        }
        for label, (simulation, transfers, path) in cases.items():
            with self.subTest(label), self.assertRaisesRegex(ValueError, "current expert input"):
                build_report.validate_inputs(simulation, transfers, self.team_path, expert_path=path)
        expert_path.write_text('{"schema_version": 1, "edited": true}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "current expert input"):
            build_report.validate_inputs(pinned, pinned, self.team_path, expert_path=expert_path)


class HTMLRenderingTests(unittest.TestCase):
    def test_csv_names_and_news_are_visible_text_not_active_html(self):
        name = '<img src=x onerror="alert(1)"> & O\'Brien'
        news = '<script>alert("injury")</script> <b>Fitness & form</b>'
        document = {
            "title": "Report <svg onload=alert(1)>",
            "blocks": [
                build_report.table(["Player", "News"], [[name, news]]),
                build_report.text_block(name + ": " + news),
                {"kind": "list", "items": [news]},
            ],
        }
        rendered = build_report.render_html(document)
        parsed = RenderedHTML(rendered)
        tags = {tag for tag, _ in parsed.elements}
        self.assertTrue({"table", "td", "p", "li"}.issubset(tags))
        self.assertTrue({"script", "img", "svg", "b"}.isdisjoint(tags))
        self.assertIn(name, "".join(parsed.text))
        self.assertIn(news, "".join(parsed.text))
        self.assertIn("&lt;script&gt;", rendered)
        for _, attributes in parsed.elements:
            self.assertFalse(any(key.startswith("on") for key in attributes))

    def test_report_needs_no_external_fonts_stylesheets_or_scripts(self):
        rendered = build_report.render_html({
            "title": "Offline report",
            "blocks": [build_report.text_block(
                "Source: [upstream data](https://github.com/olbauday/FPL-Core-Insights)"
            )],
        })
        parsed = RenderedHTML(rendered)
        self.assertIn("style", {tag for tag, _ in parsed.elements})
        for tag, attributes in parsed.elements:
            self.assertNotIn(tag, {"script", "link", "iframe", "object", "embed"})
            self.assertNotIn("src", attributes)
        self.assertNotRegex(rendered, r"(?i)@import|@font-face|url\s*\(")
        # Ordinary source links are allowed; they do not load a rendering dependency.
        self.assertTrue(any(tag == "a" and attrs.get("href", "").startswith("https://")
                            for tag, attrs in parsed.elements))


class ExpertViewTests(unittest.TestCase):
    """The Expert view compares picks with the model and keeps web text inert."""

    def setUp(self):
        hostile = '<script>alert("x")</script> [click](javascript:alert(1))'
        source = {"url": "https://www.example.com/news(1)", "publisher": "<img src=x onerror=alert(1)>]Example",
                  "published": "2026-12-04", "quote": hostile}
        self.sim = {"captain": "Haaland", "vice_captain": "Saka"}
        self.transfers = {
            "players": [
                {"pid": "1", "name": "Haaland", "club": "Man City", "position": "FWD", "total_points": 20.0, "owned": True},
                {"pid": "2", "name": "Saka", "club": "Arsenal", "position": "MID", "total_points": 9.0, "owned": True,
                 "availability": 0.0, "local_availability": 1.0, "weekly_availability": [0.0, 0.5, 0.5]},
                {"pid": "3", "name": "Palmer", "club": "Chelsea", "position": "MID", "total_points": 12.0, "owned": False},
            ],
            "moves": [{"out": ["Saka"], "in": ["Palmer"], "out_ids": ["2"], "in_ids": ["3"], "net_gain": 1.5}],
            "expert_input": {"applied": True, "collected_at": "2026-12-04T18:00:00+00:00",
                             "news": [{"pid": "2", "player": "Saka", "club": "Arsenal", "status": "out",
                                       "availability_by_gw": {"12": 0.0, "13": 0.5}, "summary": hostile, "sources": [source]}],
                             "picks": [{"type": "captain", "pid": "3", "player": "Palmer", "club": "Chelsea", "note": "",
                                        "sources": [source]}]},
        }
        self.transfers["single_moves"] = self.transfers["moves"]

    def test_expert_view_compares_with_model_and_renders_safely(self):
        blocks = build_report.expert_blocks(self.sim, self.transfers, "GW12–14", [12, 13, 14])
        news_table = next(b for b in blocks if b["kind"] == "table")
        self.assertEqual(news_table["rows"][0][3:7], ["100%", "0%", "50%", "50%"])
        differences = next(b for b in blocks if b["kind"] == "list")["items"]
        self.assertTrue(any("Palmer" in item and "not in your squad" in item for item in differences))
        self.assertTrue(any("leading package buys **Palmer**" in item for item in differences))
        # expert_input rejects markup in text fields; the HTML renderer must stay inert regardless.
        parsed = RenderedHTML(build_report.render_html({"title": "Report", "blocks": blocks}))
        self.assertTrue({"script", "img"}.isdisjoint(tag for tag, _ in parsed.elements))
        self.assertIn('<script>alert("x")</script>', "".join(parsed.text))
        links = [attrs["href"] for tag, attrs in parsed.elements if tag == "a"]
        self.assertEqual(links, ["https://www.example.com/news%281%29"])

    def test_expert_backing_is_shown_for_players_the_package_sells(self):
        picks = self.transfers["expert_input"]["picks"]
        picks.append({**picks[0], "type": "transfer_in", "pid": "2", "player": "Saka", "club": "Arsenal", "note": "3 of 4 writers"})
        blocks = build_report.expert_blocks(self.sim, self.transfers, "GW12–14", [12, 13, 14])
        differences = next(b for b in blocks if b["kind"] == "list")["items"]
        self.assertIn("The leading package sells **Saka**, whom experts back: 3 of 4 writers.", differences)
        picks_table = [b for b in blocks if b["kind"] == "table"][1]
        saka = next(row for row in picks_table["rows"] if row[1] == "Saka")
        self.assertTrue(saka[-1].startswith("3 of 4 writers; "))
        self.assertIn("2026-12-04", saka[-1])

    def test_missing_expert_input_explains_how_to_collect_it(self):
        self.transfers["expert_input"] = {"applied": False, "reason": "No expert-input.json found."}
        blocks = build_report.expert_blocks(self.sim, self.transfers, "GW12–14", [12, 13, 14])
        self.assertIn("No expert-input.json found.", blocks[1]["text"])
        self.assertIn("/expert-scan", blocks[1]["text"])


if __name__ == "__main__":
    unittest.main()
