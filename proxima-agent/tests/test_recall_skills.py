"""Tests for proxima_agent.recall.skills — the cross-session skill store and retriever."""
import json
import os
import tempfile
import unittest
from pathlib import Path


class TestEMA(unittest.TestCase):
    """Test Exponential Moving Average calculation."""

    def test_ema_success_from_zero(self):
        from proxima_agent.recall.skills import _update_ema
        rate = _update_ema(0.0, True)
        self.assertAlmostEqual(rate, 0.3)  # α=0.3: 0.3*1 + 0.7*0

    def test_ema_failure_from_high(self):
        from proxima_agent.recall.skills import _update_ema
        rate = _update_ema(0.9, False)
        self.assertAlmostEqual(rate, 0.63)  # 0.3*0 + 0.7*0.9

    def test_ema_convergence_to_proven(self):
        """After enough successes, EMA crosses 0.80 threshold."""
        from proxima_agent.recall.skills import _update_ema
        rate = 0.0
        for _ in range(5):
            rate = _update_ema(rate, True)
        self.assertGreaterEqual(rate, 0.80)

    def test_ema_rapid_demotion(self):
        """After consecutive failures, EMA drops below 0.50 (demotion)."""
        from proxima_agent.recall.skills import _update_ema
        rate = 0.85
        for _ in range(3):
            rate = _update_ema(rate, False)
        self.assertLess(rate, 0.50)


class TestSkillStore(unittest.TestCase):
    """Test SkillStore CRUD and lifecycle."""

    def setUp(self):
        from proxima_agent.recall.skills import SkillStore
        self._orig_db_path = None
        self._tmpdir = tempfile.mkdtemp()
        self._db_file = os.path.join(self._tmpdir, "test_skills.db")

        import proxima_agent.recall.skills as skills_mod
        self._orig_db_path = skills_mod._db_path
        skills_mod._db_path = lambda: Path(self._db_file)

        self.store = SkillStore()

    def tearDown(self):
        self.store.close()
        import proxima_agent.recall.skills as skills_mod
        skills_mod._db_path = self._orig_db_path
        try:
            os.remove(self._db_file)
            os.rmdir(self._tmpdir)
        except OSError:
            pass

    def test_save_candidate(self):
        skill = self.store.save_candidate({
            "name": "test_create",
            "trigger": ["test"],
            "capabilities": ["coding"],
            "guidance": ["Do X"],
        })
        self.assertEqual(skill.status, "candidate")
        self.assertEqual(skill.name, "test_create")
        self.assertEqual(skill.uses, 0)

    def test_never_directly_proven(self):
        skill = self.store.save_candidate({
            "name": "test_never_proven",
            "trigger": ["test"],
        })
        self.assertEqual(skill.status, "candidate")

    def test_promotion_after_quality_gates(self):
        self.store.save_candidate({
            "name": "test_promote",
            "trigger": ["test"],
            "capabilities": ["coding"],
            "guidance": ["Do X"],
        })
        # Promotion needs >= 3 uses and EMA >= 0.80; from 0 that takes 5 successes.
        for _ in range(5):
            self.store.record_use("test_promote", True)
        skill = self.store.get("test_promote")
        self.assertEqual(skill.status, "proven")
        self.assertGreaterEqual(skill.success_rate, 0.80)

    def test_no_promotion_with_failures(self):
        self.store.save_candidate({
            "name": "test_no_promote",
            "trigger": ["test"],
        })
        self.store.record_use("test_no_promote", True)
        self.store.record_use("test_no_promote", False)
        self.store.record_use("test_no_promote", True)
        skill = self.store.get("test_no_promote")
        self.assertEqual(skill.status, "candidate")

    def test_auto_demotion(self):
        """Proven skill demotes when EMA drops below thresholds."""
        self.store.save_candidate({
            "name": "test_demote",
            "trigger": ["test"],
        })
        # Promote it first (6 successes → EMA ~0.882)
        for _ in range(6):
            self.store.record_use("test_demote", True)
        skill = self.store.get("test_demote")
        self.assertEqual(skill.status, "proven")

        # 3 failures: EMA drops below 0.50 → demoted to candidate
        for _ in range(3):
            self.store.record_use("test_demote", False)
        skill = self.store.get("test_demote")
        self.assertEqual(skill.status, "candidate")

    def test_auto_deprecation(self):
        """Candidate skill is deprecated when EMA drops below 20%."""
        self.store.save_candidate({
            "name": "test_deprecate",
            "trigger": ["test"],
        })
        self.store.record_use("test_deprecate", True)
        for _ in range(6):
            self.store.record_use("test_deprecate", False)
        skill = self.store.get("test_deprecate")
        self.assertEqual(skill.status, "deprecated")

    def test_skill_evolution(self):
        """Saving same name evolves (bumps version, merges guidance)."""
        self.store.save_candidate({
            "name": "test_evolve",
            "trigger": ["v1"],
            "guidance": ["Step A"],
        })
        self.store.save_candidate({
            "name": "test_evolve",
            "trigger": ["v2"],
            "guidance": ["Step B"],
        })
        skill = self.store.get("test_evolve")
        self.assertEqual(skill.version, 2)
        self.assertIn("Step A", skill.guidance)
        self.assertIn("Step B", skill.guidance)

    def test_fuzzy_name_match(self):
        self.store.save_candidate({
            "name": "gmail_send_email",
            "trigger": ["gmail"],
        })
        match = self.store.fuzzy_name_match("send_email_gmail")
        self.assertIsNotNone(match)
        self.assertEqual(match.name, "gmail_send_email")

    def test_purge_stale(self):
        """Deprecated skills older than 180 days get purged."""
        from datetime import datetime, timezone, timedelta
        old_date = (datetime.now(timezone.utc) - timedelta(days=200)).isoformat()
        self.store.save_candidate({"name": "old_skill", "trigger": ["old"]})
        self.store.conn.execute(
            "UPDATE skills SET status='deprecated', updated_at=? WHERE name='old_skill'",
            (old_date,)
        )
        self.store.conn.commit()
        count = self.store.purge_stale()
        self.assertEqual(count, 1)
        self.assertIsNone(self.store.get("old_skill"))


class TestSkillRetriever(unittest.TestCase):
    """Test weighted applicability scoring."""

    def setUp(self):
        from proxima_agent.recall.skills import SkillStore, SkillRetriever
        self._tmpdir = tempfile.mkdtemp()
        self._db_file = os.path.join(self._tmpdir, "test_skills2.db")

        import proxima_agent.recall.skills as skills_mod
        self._orig_db_path = skills_mod._db_path
        skills_mod._db_path = lambda: Path(self._db_file)

        self.store = SkillStore()
        self.retriever = SkillRetriever(self.store)

        self.store.save_candidate({
            "name": "gmail_attach",
            "trigger": ["gmail", "attachment", "send email"],
            "capabilities": ["browser", "file"],
            "workflow": "browser_research",
            "guidance": ["Wait for attachment chip before clicking Send"],
        })
        for _ in range(6):
            self.store.record_use("gmail_attach", True)

    def tearDown(self):
        self.store.close()
        import proxima_agent.recall.skills as skills_mod
        skills_mod._db_path = self._orig_db_path
        try:
            os.remove(self._db_file)
            os.rmdir(self._tmpdir)
        except OSError:
            pass

    def test_matching_skill_found(self):
        results = self.retriever.keyword_search(
            capabilities=["browser", "file"],
            workflow="browser_research",
            user_message="Send email with attachment via gmail",
        )
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].name, "gmail_attach")

    def test_no_match_wrong_caps(self):
        results = self.retriever.keyword_search(
            capabilities=["shell"],
            workflow="bug_fix",
            user_message="compile the project",
        )
        self.assertEqual(len(results), 0)

    def test_max_skills_limit(self):
        """Max 3 skills returned (MAX_SKILLS_INJECTED)."""
        results = self.retriever.keyword_search(
            capabilities=["browser"],
            workflow="browser_research",
            user_message="gmail",
            top_k=3,
        )
        self.assertLessEqual(len(results), 3)


class TestSkillInjectionFormat(unittest.TestCase):
    """Test compact skill hint formatting."""

    def test_empty_skills(self):
        from proxima_agent.recall.skills import format_skill_hints
        result = format_skill_hints([])
        self.assertEqual(result, "")

    def test_format_proven_skills(self):
        from proxima_agent.recall.skills import format_skill_hints, Skill
        mock_row = {
            "name": "gmail_attach",
            "version": 1,
            "trigger_json": '["gmail"]',
            "caps_json": '["browser"]',
            "workflow": "general",
            "guidance_json": '["Wait for chip", "Verify attachment"]',
            "neg_guidance_json": '["Never click Send before upload"]',
            "verification_json": "[]",
            "evidence_json": "[]",
            "failure_json": "[]",
            "success_rate": 0.92,
            "uses": 5,
            "status": "proven",
            "created_at": "2026-01-01",
            "updated_at": "2026-06-28",
        }
        skill = Skill(mock_row)
        result = format_skill_hints([skill])
        self.assertIn("PROVEN PATTERNS:", result)
        self.assertIn("gmail_attach", result)
        self.assertIn("92%", result)

    def test_max_token_budget(self):
        """Skill hints must not exceed MAX_SKILL_TOKENS."""
        from proxima_agent.recall.skills import format_skill_hints, Skill
        skills = []
        for i in range(10):
            mock_row = {
                "name": f"skill_{i}",
                "version": 1,
                "trigger_json": "[]",
                "caps_json": "[]",
                "workflow": "general",
                "guidance_json": json.dumps([f"Guidance line {i} with extra text to make it longer"]),
                "neg_guidance_json": json.dumps([f"Negative guidance {i}"]),
                "verification_json": "[]",
                "evidence_json": "[]",
                "failure_json": "[]",
                "success_rate": 0.9,
                "uses": 5,
                "status": "proven",
                "created_at": "2026-01-01",
                "updated_at": "2026-06-28",
            }
            skills.append(Skill(mock_row))

        result = format_skill_hints(skills, max_tokens=200)
        # ~4 chars per token.
        approx_tokens = len(result) // 4
        self.assertLessEqual(approx_tokens, 250)  # with some margin


class TestCandidateFlow(unittest.TestCase):
    """Test candidate skill retrieval, scoring, and post-turn record_use loop."""

    def setUp(self):
        from proxima_agent.recall.skills import SkillStore, SkillRetriever
        self._tmpdir = tempfile.mkdtemp()
        self._db_file = os.path.join(self._tmpdir, "test_skills_candidate.db")

        import proxima_agent.recall.skills as skills_mod
        self._orig_db_path = skills_mod._db_path
        skills_mod._db_path = lambda: Path(self._db_file)

        self.store = SkillStore()
        self.retriever = SkillRetriever(self.store)

    def tearDown(self):
        self.store.close()
        import proxima_agent.recall.skills as skills_mod
        skills_mod._db_path = self._orig_db_path
        try:
            os.remove(self._db_file)
            os.rmdir(self._tmpdir)
        except OSError:
            pass

    def test_candidate_retrieval_and_scoring(self):
        skill = self.store.save_candidate({
            "name": "test_candidate",
            "trigger": ["chrome", "site"],
            "capabilities": ["browser"],
            "workflow": "browser_research",
            "guidance": ["Use ChromeBrowser for scraping"],
        })
        self.assertEqual(skill.status, "candidate")
        self.assertEqual(skill.success_rate, 0.0)

        results = self.retriever.keyword_search(
            capabilities=["browser"],
            workflow="browser_research",
            user_message="Open chrome site",
        )

        # The cold-start prior (~0.5) lets a 0.0-EMA candidate be retrieved as a trial.
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].name, "test_candidate")

class TestSkillSystemModernBehavior(unittest.TestCase):
    """Cold-start confidence and the proven-vs-trial injection policy."""

    def setUp(self):
        from proxima_agent.recall.skills import SkillStore, SkillRetriever
        self._tmpdir = tempfile.mkdtemp()
        self._db_file = os.path.join(self._tmpdir, "test_skills_modern.db")
        import proxima_agent.recall.skills as skills_mod
        self._orig_db_path = skills_mod._db_path
        skills_mod._db_path = lambda: Path(self._db_file)
        self.store = SkillStore()
        self.retriever = SkillRetriever(self.store)

    def tearDown(self):
        self.store.close()
        import proxima_agent.recall.skills as skills_mod
        skills_mod._db_path = self._orig_db_path
        try:
            os.remove(self._db_file)
            os.rmdir(self._tmpdir)
        except OSError:
            pass

    def test_effective_rate_cold_start_is_neutral(self):
        from proxima_agent.recall.skills import Skill
        fresh = Skill({"name": "x", "success_rate": 0.0, "uses": 0, "status": "candidate"})
        # uses=0 → prior mean (0.5), regardless of the 0.0 seed.
        self.assertAlmostEqual(self.retriever._effective_rate(fresh), 0.5)

    def test_effective_rate_converges_to_ema(self):
        from proxima_agent.recall.skills import Skill
        seasoned = Skill({"name": "x", "success_rate": 0.9, "uses": 20, "status": "proven"})
        self.assertGreater(self.retriever._effective_rate(seasoned), 0.85)

    def test_injection_policy_proven_and_trial_budget(self):
        from proxima_agent.recall.skills import TRIAL_INJECTION_BUDGET
        self.store.save_candidate({
            "name": "proven_browser", "trigger": ["gmail"],
            "capabilities": ["browser"], "workflow": "browser_research",
            "guidance": ["g"],
        })
        for _ in range(6):
            self.store.record_use("proven_browser", True)
        # Two fresh candidates compete for the single trial slot.
        for n in ("cand_one", "cand_two"):
            self.store.save_candidate({
                "name": n, "trigger": ["gmail"], "capabilities": ["browser"],
                "workflow": "browser_research", "guidance": ["g"],
            })

        results = self.retriever.keyword_search(
            capabilities=["browser"], workflow="browser_research",
            user_message="open gmail", top_k=5,
        )
        names = [s.name for s in results]
        self.assertIn("proven_browser", names)
        trial_count = sum(1 for s in results if s.status != "proven")
        self.assertLessEqual(trial_count, TRIAL_INJECTION_BUDGET)


if __name__ == "__main__":
    unittest.main()
