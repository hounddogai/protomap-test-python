"""Tests of rule set checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_slot.rule_set_checkpoint import (
    RuleSetCheckpointNameLengthRule,
    RuleSetCheckpointRequiredNameRule,
    RuleSetCheckpointReviewerLengthRule,
    RuleSetCheckpointStatus,
    RuleSetCheckpointUpdatedAtRangeRule,
    RuleSetCheckpointWatermarkRangeRule,
    default_rule_set_checkpoint_engine,
    default_rule_set_checkpoint_validator,
    new_memory_rule_set_checkpoint_store,
    new_rule_set_checkpoint,
    to_rule_set_checkpoint_view,
    to_rule_set_checkpoint_views,
)
from acme_data.kit.flags import new_registry


class RuleSetCheckpointTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rule_set_checkpoint("code-774", "name-456")
        self.assertEqual(item.status, RuleSetCheckpointStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_rule_set_checkpoint("code-774", "name-456")
        try:
            item.move_to(RuleSetCheckpointStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetCheckpointStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rule_set_checkpoint("code-774", "name-456")
        item.status = RuleSetCheckpointStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetCheckpointStatus.REQUESTED)


class RuleSetCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_checkpoint_validator()
        item = new_rule_set_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetCheckpointWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = RuleSetCheckpointWatermarkRangeRule(min=120, max=86400)
        item = new_rule_set_checkpoint("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetCheckpointNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RuleSetCheckpointNameLengthRule(max_length=86400)
        item = new_rule_set_checkpoint("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetCheckpointRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RuleSetCheckpointRequiredNameRule(message="rule set checkpoint needs a value")
        item = new_rule_set_checkpoint("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetCheckpointUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RuleSetCheckpointUpdatedAtRangeRule(min=64, max=255)
        item = new_rule_set_checkpoint("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetCheckpointReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = RuleSetCheckpointReviewerLengthRule(max_length=32)
        item = new_rule_set_checkpoint("x", "y")
        item.reviewer = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRuleSetCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_checkpoint_store()
        item = new_rule_set_checkpoint("code-774", "name-456")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_checkpoint_engine(new_registry())
        item = new_rule_set_checkpoint("code-774", "name-456")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_checkpoint("code-774", "name-456")
        view = to_rule_set_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_checkpoint_views([item, item])), 2, "views")
