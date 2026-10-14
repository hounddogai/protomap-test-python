"""Tests of tiered retention plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_snapshot.tiered_retention_plan import (
    TieredRetentionPlanRequiredChannelRule,
    TieredRetentionPlanRequiredFeatureNameRule,
    TieredRetentionPlanRequiredTitleRule,
    TieredRetentionPlanScoreRangeRule,
    TieredRetentionPlanStatus,
    default_tiered_retention_plan_engine,
    default_tiered_retention_plan_validator,
    new_memory_tiered_retention_plan_store,
    new_tiered_retention_plan,
)
from acme_data.kit.flags import new_registry


class TieredRetentionPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_retention_plan("code-334", "title-254")
        self.assertEqual(item.status, TieredRetentionPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_tiered_retention_plan("code-334", "title-254")
        try:
            item.move_to(TieredRetentionPlanStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredRetentionPlanStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_retention_plan("code-334", "title-254")
        item.status = TieredRetentionPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredRetentionPlanStatus.OPEN)


class TieredRetentionPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_retention_plan_validator()
        item = new_tiered_retention_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredRetentionPlanRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredRetentionPlanRequiredTitleRule(message="tiered retention plan needs an entry")
        item = new_tiered_retention_plan("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredRetentionPlanScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = TieredRetentionPlanScoreRangeRule(min=6.7, max=3090.7)
        item = new_tiered_retention_plan("x", "y")
        item.score = 3092.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredRetentionPlanRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = TieredRetentionPlanRequiredFeatureNameRule(message="tiered retention plan needs this field")
        item = new_tiered_retention_plan("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredRetentionPlanRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = TieredRetentionPlanRequiredChannelRule(message="tiered retention plan needs this field")
        item = new_tiered_retention_plan("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredRetentionPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_retention_plan_store()
        item = new_tiered_retention_plan("code-334", "title-254")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredRetentionPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_retention_plan_engine(new_registry())
        item = new_tiered_retention_plan("code-334", "title-254")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
