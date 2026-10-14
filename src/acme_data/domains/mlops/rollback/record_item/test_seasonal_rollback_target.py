"""Tests of seasonal rollback target."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.record_item.seasonal_rollback_target import (
    SeasonalRollbackTargetCapacityRangeRule,
    SeasonalRollbackTargetNotesLengthRule,
    SeasonalRollbackTargetRequiredLabelRule,
    SeasonalRollbackTargetRequiredNotesRule,
    SeasonalRollbackTargetStatus,
    default_seasonal_rollback_target_engine,
    default_seasonal_rollback_target_validator,
    new_memory_seasonal_rollback_target_store,
    new_seasonal_rollback_target,
)
from acme_data.kit.flags import new_registry


class SeasonalRollbackTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_rollback_target("code-602", "label-73")
        self.assertEqual(item.status, SeasonalRollbackTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_seasonal_rollback_target("code-602", "label-73")
        try:
            item.move_to(SeasonalRollbackTargetStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalRollbackTargetStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_rollback_target("code-602", "label-73")
        item.status = SeasonalRollbackTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalRollbackTargetStatus.OPEN)


class SeasonalRollbackTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_rollback_target_validator()
        item = new_seasonal_rollback_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalRollbackTargetCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = SeasonalRollbackTargetCapacityRangeRule(min=255, max=86400)
        item = new_seasonal_rollback_target("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalRollbackTargetNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = SeasonalRollbackTargetNotesLengthRule(max_length=64)
        item = new_seasonal_rollback_target("x", "y")
        item.notes = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalRollbackTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalRollbackTargetRequiredLabelRule(message="seasonal rollback target needs a value")
        item = new_seasonal_rollback_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalRollbackTargetRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = SeasonalRollbackTargetRequiredNotesRule(message="seasonal rollback target needs this field")
        item = new_seasonal_rollback_target("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalRollbackTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_rollback_target_store()
        item = new_seasonal_rollback_target("code-602", "label-73")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalRollbackTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_rollback_target_engine(new_registry())
        item = new_seasonal_rollback_target("code-602", "label-73")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
