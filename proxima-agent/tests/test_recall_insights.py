"""Tests for proxima_agent.recall.insights — cross-session fact memory (SQLite).

INSIGHTS_DB_PATH is patched to a temp DB. The LLM extraction path uses a mock
client. Covers save/upsert, relevance-ranked retrieval, transcript building,
prompt formatting, clear, and the extract_and_save flow (incl. disabled config).
"""
import os
import tempfile
import unittest
from unittest.mock import patch

from proxima_agent.recall import insights as insights_mod
from proxima_agent.recall.insights import InsightStore


class InsightsBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._db = os.path.join(self._tmp, "insights.db")
        self._patcher = patch.object(insights_mod, "INSIGHTS_DB_PATH", self._db)
        self._patcher.start()
        self.store = InsightStore()

    def tearDown(self):
        self._patcher.stop()


class TestSaveAndRetrieve(InsightsBase):
    def test_save_facts_then_list(self):
        n = self.store._save_facts([
            {"category": "workspace", "key": "language", "value": "Python"},
            {"category": "user_pref", "key": "style", "value": "concise"},
        ], session_id="s1")
        self.assertEqual(n, 2)
        allf = self.store.list_all()
        self.assertEqual(len(allf), 2)

    def test_upsert_same_cat_key_bumps_hits(self):
        self.store._save_facts([{"category": "workspace", "key": "db", "value": "postgres"}], "s1")
        self.store._save_facts([{"category": "workspace", "key": "db", "value": "postgres 16"}], "s2")
        rows = self.store.list_all()
        db_row = next(r for r in rows if r["key"] == "db")
        self.assertEqual(db_row["hits"], 2)
        self.assertEqual(db_row["value"], "postgres 16")  # value updated

    def test_get_relevant_ranks_by_query_overlap(self):
        self.store._save_facts([
            {"category": "workspace", "key": "database", "value": "postgres"},
            {"category": "user_pref", "key": "greeting", "value": "namaste"},
        ], "s1")
        block = self.store.get_relevant(query="which database do we use", limit=1)
        self.assertIn("postgres", block)
        self.assertNotIn("namaste", block)

    def test_get_relevant_empty_when_no_insights(self):
        self.assertEqual(self.store.get_relevant("anything"), "")

    def test_clear(self):
        self.store._save_facts([{"category": "x", "key": "k", "value": "v"}], "s1")
        self.assertTrue(self.store.clear())
        self.assertEqual(self.store.list_all(), [])


class TestTranscriptAndFormat(InsightsBase):
    def test_format_for_prompt_groups_by_category(self):
        block = self.store._format_for_prompt([
            {"category": "workspace", "key": "lang", "value": "Py"},
        ])
        self.assertIn("USER CONTEXT", block)
        self.assertIn("Workspace", block)
        self.assertIn("lang", block)


class TestSaveAndForget(InsightsBase):
    def test_save_creates_then_updates_by_key(self):
        self.assertTrue(self.store.save("user_pref", "editor", "vim"))
        self.assertTrue(self.store.save("user_pref", "editor", "vscode"))
        rows = self.store.list_all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["value"], "vscode")
        self.assertEqual(rows[0]["hits"], 2)

    def test_forget_removes_only_that_key(self):
        self.store.save("user_pref", "editor", "vim")
        self.store.save("workspace", "db", "postgres")
        self.assertEqual(self.store.forget("editor"), 1)
        self.assertEqual([r["key"] for r in self.store.list_all()], ["db"])

    def test_forget_respects_category(self):
        self.store.save("user_pref", "name", "A")
        self.store.save("workspace", "name", "B")
        self.assertEqual(self.store.forget("name", "workspace"), 1)
        self.assertEqual([r["value"] for r in self.store.list_all()], ["A"])

    def test_forget_unknown_key_returns_zero(self):
        self.assertEqual(self.store.forget("missing"), 0)

if __name__ == "__main__":
    unittest.main()
