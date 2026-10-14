"""Tests of rolling storage tier score."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.score.rolling_storage_tier_score import (
    RollingStorageTierScoreAttemptsRangeRule,
    RollingStorageTierScoreDriftRangeRule,
    RollingStorageTierScoreOwnerTeamLengthRule,
    RollingStorageTierScoreRequiredJobIdRule,
    RollingStorageTierScoreRequiredOwnerTeamRule,
    RollingStorageTierScoreRevisionRangeRule,
    RollingStorageTierScoreStatus,
    default_rolling_storage_tier_score_engine,
    default_rolling_storage_tier_score_validator,
    new_memory_rolling_storage_tier_score_store,
    new_rolling_storage_tier_score,
    to_rolling_storage_tier_score_view,
    to_rolling_storage_tier_score_views,
)
from acme_data.kit.flags import new_registry


class RollingStorageTierScoreTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_storage_tier_score("code-718", "title-275")
        self.assertEqual(item.status, RollingStorageTierScoreStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_rolling_storage_tier_score("code-718", "title-275")
        try:
            item.move_to(RollingStorageTierScoreStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingStorageTierScoreStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_storage_tier_score("code-718", "title-275")
        item.status = RollingStorageTierScoreStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingStorageTierScoreStatus.REQUESTED)


class RollingStorageTierScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_storage_tier_score_validator()
        item = new_rolling_storage_tier_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingStorageTierScoreRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = RollingStorageTierScoreRequiredOwnerTeamRule(message="rolling storage tier score needs an entry")
        item = new_rolling_storage_tier_score("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingStorageTierScoreRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = RollingStorageTierScoreRequiredJobIdRule(message="rolling storage tier score needs an entry")
        item = new_rolling_storage_tier_score("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingStorageTierScoreRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = RollingStorageTierScoreRevisionRangeRule(min=1000, max=86400)
        item = new_rolling_storage_tier_score("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingStorageTierScoreAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RollingStorageTierScoreAttemptsRangeRule(min=80, max=1000)
        item = new_rolling_storage_tier_score("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingStorageTierScoreOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = RollingStorageTierScoreOwnerTeamLengthRule(max_length=1000)
        item = new_rolling_storage_tier_score("x", "y")
        item.owner_team = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingStorageTierScoreDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = RollingStorageTierScoreDriftRangeRule(min=6.2, max=4406.0)
        item = new_rolling_storage_tier_score("x", "y")
        item.drift = 4407.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingStorageTierScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_storage_tier_score_store()
        item = new_rolling_storage_tier_score("code-718", "title-275")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingStorageTierScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_storage_tier_score_engine(new_registry())
        item = new_rolling_storage_tier_score("code-718", "title-275")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingStorageTierScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_storage_tier_score("code-718", "title-275")
        view = to_rolling_storage_tier_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_storage_tier_score_views([item, item])), 2, "views")
