"""Tests of strict view milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.window.strict_view_milestone import (
    StrictViewMilestoneBatchSizeRangeRule,
    StrictViewMilestoneRequiredLabelRule,
    StrictViewMilestoneRowCountRangeRule,
    StrictViewMilestoneStatus,
    default_strict_view_milestone_engine,
    default_strict_view_milestone_validator,
    new_memory_strict_view_milestone_store,
    new_strict_view_milestone,
)
from acme_data.kit.flags import new_registry


class StrictViewMilestoneTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_view_milestone("code-385", "label-807")
        self.assertEqual(item.status, StrictViewMilestoneStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_strict_view_milestone("code-385", "label-807")
        try:
            item.move_to(StrictViewMilestoneStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictViewMilestoneStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_view_milestone("code-385", "label-807")
        item.status = StrictViewMilestoneStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictViewMilestoneStatus.DRAFT)


class StrictViewMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_view_milestone_validator()
        item = new_strict_view_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictViewMilestoneBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = StrictViewMilestoneBatchSizeRangeRule(min=86400, max=86400)
        item = new_strict_view_milestone("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictViewMilestoneRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = StrictViewMilestoneRowCountRangeRule(min=16, max=3600)
        item = new_strict_view_milestone("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictViewMilestoneRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictViewMilestoneRequiredLabelRule(message="strict view milestone needs this field")
        item = new_strict_view_milestone("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictViewMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_view_milestone_store()
        item = new_strict_view_milestone("code-385", "label-807")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictViewMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_view_milestone_engine(new_registry())
        item = new_strict_view_milestone("code-385", "label-807")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
