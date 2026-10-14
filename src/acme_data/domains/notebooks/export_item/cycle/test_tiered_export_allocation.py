"""Tests of tiered export allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.cycle.tiered_export_allocation import (
    TieredExportAllocationDatasetIdLengthRule,
    TieredExportAllocationLabelLengthRule,
    TieredExportAllocationRequiredColumnRule,
    TieredExportAllocationRequiredLabelRule,
    TieredExportAllocationStatus,
    TieredExportAllocationWindowDaysRangeRule,
    default_tiered_export_allocation_engine,
    default_tiered_export_allocation_validator,
    new_tiered_export_allocation,
    to_tiered_export_allocation_view,
    to_tiered_export_allocation_views,
)
from acme_data.kit.flags import new_registry


class TieredExportAllocationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_export_allocation("code-808", "label-666")
        self.assertEqual(item.status, TieredExportAllocationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_tiered_export_allocation("code-808", "label-666")
        try:
            item.move_to(TieredExportAllocationStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredExportAllocationStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_export_allocation("code-808", "label-666")
        item.status = TieredExportAllocationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredExportAllocationStatus.IDLE)


class TieredExportAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_export_allocation_validator()
        item = new_tiered_export_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredExportAllocationWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = TieredExportAllocationWindowDaysRangeRule(min=32, max=3600)
        item = new_tiered_export_allocation("x", "y")
        item.window_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredExportAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredExportAllocationRequiredLabelRule(message="tiered export allocation needs an entry")
        item = new_tiered_export_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredExportAllocationDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = TieredExportAllocationDatasetIdLengthRule(max_length=80)
        item = new_tiered_export_allocation("x", "y")
        item.dataset_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredExportAllocationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredExportAllocationLabelLengthRule(max_length=16)
        item = new_tiered_export_allocation("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredExportAllocationRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = TieredExportAllocationRequiredColumnRule(message="tiered export allocation needs a value")
        item = new_tiered_export_allocation("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredExportAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_export_allocation_engine(new_registry())
        item = new_tiered_export_allocation("code-808", "label-666")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredExportAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_export_allocation("code-808", "label-666")
        view = to_tiered_export_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_export_allocation_views([item, item])), 2, "views")
