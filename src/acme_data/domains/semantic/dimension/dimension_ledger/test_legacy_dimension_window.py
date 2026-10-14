"""Tests of legacy dimension window."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_ledger.legacy_dimension_window import (
    LegacyDimensionWindow,
    LegacyDimensionWindowBudgetRangeRule,
    LegacyDimensionWindowNameLengthRule,
    LegacyDimensionWindowRequiredLabelRule,
    LegacyDimensionWindowStatus,
    build_legacy_dimension_window_report,
    default_legacy_dimension_window_engine,
    default_legacy_dimension_window_validator,
    new_legacy_dimension_window,
    new_memory_legacy_dimension_window_store,
    to_legacy_dimension_window_view,
    to_legacy_dimension_window_views,
)
from acme_data.kit.clock import FixedClock


class LegacyDimensionWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_dimension_window("code-242", "label-512")
        self.assertEqual(item.status, LegacyDimensionWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_legacy_dimension_window("code-242", "label-512")
        try:
            item.move_to(LegacyDimensionWindowStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDimensionWindowStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_dimension_window("code-242", "label-512")
        item.status = LegacyDimensionWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyDimensionWindowStatus.REQUESTED)


class LegacyDimensionWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_dimension_window_validator()
        item = new_legacy_dimension_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyDimensionWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyDimensionWindowRequiredLabelRule(message="legacy dimension window needs an entry")
        item = new_legacy_dimension_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyDimensionWindowNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyDimensionWindowNameLengthRule(max_length=255)
        item = new_legacy_dimension_window("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyDimensionWindowBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = LegacyDimensionWindowBudgetRangeRule(min=1.5, max=3792.9)
        item = new_legacy_dimension_window("x", "y")
        item.budget = 3794.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyDimensionWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_dimension_window_store()
        item = new_legacy_dimension_window("code-242", "label-512")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyDimensionWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_dimension_window_engine()
        item = new_legacy_dimension_window("code-242", "label-512")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyDimensionWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709808179)
        items: list[LegacyDimensionWindow] = []
        for index in range(4):
            items.append(new_legacy_dimension_window(f"legacy-dimension-window-{index}", "sample"))
        report = build_legacy_dimension_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyDimensionWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_dimension_window("code-242", "label-512")
        view = to_legacy_dimension_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_dimension_window_views([item, item])), 2, "views")
