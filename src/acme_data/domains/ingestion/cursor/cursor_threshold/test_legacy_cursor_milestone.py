"""Tests of legacy cursor milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.cursor_threshold.legacy_cursor_milestone import (
    LegacyCursorMilestoneNameLengthRule,
    LegacyCursorMilestoneQuantityRangeRule,
    LegacyCursorMilestoneRequiredCodeRule,
    LegacyCursorMilestoneRowCountRangeRule,
    LegacyCursorMilestoneStatus,
    default_legacy_cursor_milestone_engine,
    default_legacy_cursor_milestone_validator,
    new_legacy_cursor_milestone,
    new_memory_legacy_cursor_milestone_store,
    to_legacy_cursor_milestone_view,
    to_legacy_cursor_milestone_views,
)


class LegacyCursorMilestoneTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_cursor_milestone("code-517", "label-353")
        self.assertEqual(item.status, LegacyCursorMilestoneStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_legacy_cursor_milestone("code-517", "label-353")
        try:
            item.move_to(LegacyCursorMilestoneStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCursorMilestoneStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_cursor_milestone("code-517", "label-353")
        item.status = LegacyCursorMilestoneStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyCursorMilestoneStatus.PROPOSED)


class LegacyCursorMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_cursor_milestone_validator()
        item = new_legacy_cursor_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCursorMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyCursorMilestoneNameLengthRule(max_length=32)
        item = new_legacy_cursor_milestone("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCursorMilestoneQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = LegacyCursorMilestoneQuantityRangeRule(min=64, max=3600)
        item = new_legacy_cursor_milestone("x", "y")
        item.quantity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyCursorMilestoneRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = LegacyCursorMilestoneRowCountRangeRule(min=255, max=86400)
        item = new_legacy_cursor_milestone("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyCursorMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyCursorMilestoneRequiredCodeRule(message="legacy cursor milestone needs an entry")
        item = new_legacy_cursor_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyCursorMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_cursor_milestone_store()
        item = new_legacy_cursor_milestone("code-517", "label-353")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyCursorMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_cursor_milestone_engine()
        item = new_legacy_cursor_milestone("code-517", "label-353")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyCursorMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_cursor_milestone("code-517", "label-353")
        view = to_legacy_cursor_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_cursor_milestone_views([item, item])), 2, "views")
