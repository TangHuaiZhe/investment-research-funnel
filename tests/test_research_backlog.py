import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from research_backlog import SCHEMA, claim, enqueue, finish, list_items


class ResearchBacklogTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute(SCHEMA)
        self.addCleanup(self.db.close)

    def batch(self, decision="advance"):
        return {
            "as_of": "2026-12-07",
            "input_sha256": "a" * 64,
            "counts": {"selected": 2},
            "selected": [
                {"ticker": ticker, "name": name, "quote_date": "2026-12-07",
                 "review": {"decision": decision}}
                for ticker, name in (("SH.688110", "东芯股份"), ("SH.603986", "兆易创新"))
            ],
        }

    def test_duplicate_import_keeps_claim_and_next_position(self):
        enqueue(self.db, self.batch())
        item = claim(self.db)
        enqueue(self.db, self.batch())
        self.assertEqual(item["ticker"], "SH.688110")
        self.assertEqual(list_items(self.db)[0]["status"], "in_progress")
        self.assertEqual(claim(self.db)["ticker"], "SH.603986")
        self.assertIsNone(claim(self.db))

    def test_finish_requires_matching_facts(self):
        enqueue(self.db, self.batch())
        row = claim(self.db)
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "report.html"
            report.write_text("<h1>Research</h1>")
            facts = Path(directory) / "facts.json"
            facts.write_text(json.dumps({"research":{"ticker":"SH.999999","as_of_date":"2026-12-07"}}))
            with self.assertRaisesRegex(ValueError, "does not match"):
                finish(self.db, row["as_of"], row["ticker"], "limited", report, facts)
            facts.write_text(json.dumps({"research":{"ticker":row["ticker"],"as_of_date":"2026-12-07"}}))
            self.assertEqual(finish(self.db, row["as_of"], row["ticker"], "limited", report, facts)[0]["status"], "limited")

    def test_pending_consideration_cannot_enter_backlog(self):
        with self.assertRaisesRegex(ValueError, "has not passed"):
            enqueue(self.db, self.batch("hold"))
        self.assertEqual(list_items(self.db), [])

    def test_different_same_day_batch_cannot_append_candidates(self):
        enqueue(self.db, self.batch())
        replacement = self.batch()
        replacement["input_sha256"] = "b" * 64
        replacement["selected"][0]["ticker"] = "SH.600258"
        with self.assertRaisesRegex(ValueError, "different reviewed batch"):
            enqueue(self.db, replacement)
        self.assertEqual([row["ticker"] for row in list_items(self.db)], ["SH.688110", "SH.603986"])
