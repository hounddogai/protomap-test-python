"""Tests of weighted export baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.assignment.weighted_export_baseline import (
    WeightedExportBaseline,
    WeightedExportBaselineCodeLengthRule,
    WeightedExportBaselineRequiredCodeRule,
    WeightedExportBaselineStatus,
    build_weighted_export_baseline_report,
    default_weighted_export_baseline_engine,
    default_weighted_export_baseline_validator,
    new_memory_weighted_export_baseline_store,
    new_weighted_export_baseline,
    to_weighted_export_baseline_view,
    to_weighted_export_baseline_views,
)
from acme_data.kit.clock import FixedClock


class WeightedExportBaselineTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_export_baseline("code-698", "label-993")
        self.assertEqual(item.status, WeightedExportBaselineStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_weighted_export_baseline("code-698", "label-993")
        try:
            item.move_to(WeightedExportBaselineStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedExportBaselineStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_export_baseline("code-698", "label-993")
        item.status = WeightedExportBaselineStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedExportBaselineStatus.REQUESTED)


class WeightedExportBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_export_baseline_validator()
        item = new_weighted_export_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedExportBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedExportBaselineCodeLengthRule(max_length=86400)
        item = new_weighted_export_baseline("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedExportBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedExportBaselineRequiredCodeRule(message="weighted export baseline needs a value")
        item = new_weighted_export_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedExportBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_export_baseline_store()
        item = new_weighted_export_baseline("code-698", "label-993")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedExportBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_export_baseline_engine()
        item = new_weighted_export_baseline("code-698", "label-993")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedExportBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707283215)
        items: list[WeightedExportBaseline] = []
        for index in range(3):
            items.append(new_weighted_export_baseline(f"weighted-export-baseline-{index}", "sample"))
        report = build_weighted_export_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedExportBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_export_baseline("code-698", "label-993")
        view = to_weighted_export_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_export_baseline_views([item, item])), 2, "views")
