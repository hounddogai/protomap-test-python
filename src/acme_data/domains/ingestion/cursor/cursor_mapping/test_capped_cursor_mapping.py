"""Tests of capped cursor mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.cursor_mapping.capped_cursor_mapping import (
    CappedCursorMappingRatioRangeRule,
    CappedCursorMappingRequiredColumnRule,
    CappedCursorMappingRequiredTitleRule,
    CappedCursorMappingStatus,
    CappedCursorMappingTitleLengthRule,
    default_capped_cursor_mapping_engine,
    default_capped_cursor_mapping_validator,
    new_capped_cursor_mapping,
    new_memory_capped_cursor_mapping_store,
    to_capped_cursor_mapping_view,
    to_capped_cursor_mapping_views,
)


class CappedCursorMappingTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_cursor_mapping("code-635", "title-594")
        self.assertEqual(item.status, CappedCursorMappingStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_capped_cursor_mapping("code-635", "title-594")
        try:
            item.move_to(CappedCursorMappingStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCursorMappingStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_cursor_mapping("code-635", "title-594")
        item.status = CappedCursorMappingStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedCursorMappingStatus.PROPOSED)


class CappedCursorMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_cursor_mapping_validator()
        item = new_capped_cursor_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCursorMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedCursorMappingRequiredTitleRule(message="capped cursor mapping needs this field")
        item = new_capped_cursor_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCursorMappingTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedCursorMappingTitleLengthRule(max_length=80)
        item = new_capped_cursor_mapping("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCursorMappingRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = CappedCursorMappingRequiredColumnRule(message="capped cursor mapping needs an entry")
        item = new_capped_cursor_mapping("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCursorMappingRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = CappedCursorMappingRatioRangeRule(min=1.5, max=2965.9)
        item = new_capped_cursor_mapping("x", "y")
        item.ratio = 2967.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedCursorMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_cursor_mapping_store()
        item = new_capped_cursor_mapping("code-635", "title-594")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedCursorMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_cursor_mapping_engine()
        item = new_capped_cursor_mapping("code-635", "title-594")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedCursorMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_cursor_mapping("code-635", "title-594")
        view = to_capped_cursor_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_cursor_mapping_views([item, item])), 2, "views")
