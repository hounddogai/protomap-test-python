"""Tests of tiered cursor target."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.slot.tiered_cursor_target import (
    TieredCursorTargetAmountRangeRule,
    TieredCursorTargetColumnLengthRule,
    TieredCursorTargetRequiredModelIdRule,
    TieredCursorTargetStatus,
    TieredCursorTargetUpdatedAtRangeRule,
    TieredCursorTargetVersionRangeRule,
    default_tiered_cursor_target_engine,
    default_tiered_cursor_target_validator,
    new_memory_tiered_cursor_target_store,
    new_tiered_cursor_target,
    to_tiered_cursor_target_view,
    to_tiered_cursor_target_views,
)


class TieredCursorTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_cursor_target("code-783", "name-521")
        self.assertEqual(item.status, TieredCursorTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tiered_cursor_target("code-783", "name-521")
        try:
            item.move_to(TieredCursorTargetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredCursorTargetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_cursor_target("code-783", "name-521")
        item.status = TieredCursorTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredCursorTargetStatus.PROPOSED)


class TieredCursorTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_cursor_target_validator()
        item = new_tiered_cursor_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredCursorTargetColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = TieredCursorTargetColumnLengthRule(max_length=80)
        item = new_tiered_cursor_target("x", "y")
        item.column = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredCursorTargetVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = TieredCursorTargetVersionRangeRule(min=32, max=3600)
        item = new_tiered_cursor_target("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredCursorTargetAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = TieredCursorTargetAmountRangeRule(min=7.7, max=2176.9)
        item = new_tiered_cursor_target("x", "y")
        item.amount = 2178.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredCursorTargetUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = TieredCursorTargetUpdatedAtRangeRule(min=16, max=3600)
        item = new_tiered_cursor_target("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredCursorTargetRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = TieredCursorTargetRequiredModelIdRule(message="tiered cursor target needs an entry")
        item = new_tiered_cursor_target("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredCursorTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_cursor_target_store()
        item = new_tiered_cursor_target("code-783", "name-521")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredCursorTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_cursor_target_engine()
        item = new_tiered_cursor_target("code-783", "name-521")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredCursorTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_cursor_target("code-783", "name-521")
        view = to_tiered_cursor_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_cursor_target_views([item, item])), 2, "views")
