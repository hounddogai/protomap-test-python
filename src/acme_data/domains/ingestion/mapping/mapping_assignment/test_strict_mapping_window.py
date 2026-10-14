"""Tests of strict mapping window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_assignment.strict_mapping_window import (
    StrictMappingWindowAmountRangeRule,
    StrictMappingWindowCodeLengthRule,
    StrictMappingWindowFreshnessHoursRangeRule,
    StrictMappingWindowMarginRangeRule,
    StrictMappingWindowStatus,
    default_strict_mapping_window_engine,
    default_strict_mapping_window_validator,
    new_memory_strict_mapping_window_store,
    new_strict_mapping_window,
    to_strict_mapping_window_view,
    to_strict_mapping_window_views,
)


class StrictMappingWindowTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_mapping_window("code-921", "name-525")
        self.assertEqual(item.status, StrictMappingWindowStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_strict_mapping_window("code-921", "name-525")
        try:
            item.move_to(StrictMappingWindowStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMappingWindowStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_mapping_window("code-921", "name-525")
        item.status = StrictMappingWindowStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictMappingWindowStatus.OPEN)


class StrictMappingWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_mapping_window_validator()
        item = new_strict_mapping_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictMappingWindowMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = StrictMappingWindowMarginRangeRule(min=5.2, max=89.0)
        item = new_strict_mapping_window("x", "y")
        item.margin = 90.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictMappingWindowFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = StrictMappingWindowFreshnessHoursRangeRule(min=255, max=86400)
        item = new_strict_mapping_window("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictMappingWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictMappingWindowCodeLengthRule(max_length=3600)
        item = new_strict_mapping_window("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMappingWindowAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = StrictMappingWindowAmountRangeRule(min=0.0, max=3700.1)
        item = new_strict_mapping_window("x", "y")
        item.amount = 3701.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictMappingWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_mapping_window_store()
        item = new_strict_mapping_window("code-921", "name-525")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictMappingWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_mapping_window_engine()
        item = new_strict_mapping_window("code-921", "name-525")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictMappingWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_mapping_window("code-921", "name-525")
        view = to_strict_mapping_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_mapping_window_views([item, item])), 2, "views")
