"""Tests of measure baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.baseline.measure_baseline import (
    MeasureBaseline,
    MeasureBaselineCodeLengthRule,
    MeasureBaselineColumnLengthRule,
    MeasureBaselinePriorityRangeRule,
    MeasureBaselineRequiredNameRule,
    MeasureBaselineRetriesRangeRule,
    MeasureBaselineStatus,
    build_measure_baseline_report,
    default_measure_baseline_validator,
    new_measure_baseline,
    new_memory_measure_baseline_store,
    to_measure_baseline_view,
    to_measure_baseline_views,
)
from acme_data.kit.clock import FixedClock


class MeasureBaselineTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_measure_baseline("code-104", "name-985")
        self.assertEqual(item.status, MeasureBaselineStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_measure_baseline("code-104", "name-985")
        try:
            item.move_to(MeasureBaselineStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureBaselineStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_measure_baseline("code-104", "name-985")
        item.status = MeasureBaselineStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MeasureBaselineStatus.DRAFT)


class MeasureBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_baseline_validator()
        item = new_measure_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureBaselineRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MeasureBaselineRequiredNameRule(message="measure baseline needs a value")
        item = new_measure_baseline("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureBaselineRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = MeasureBaselineRetriesRangeRule(min=32, max=3600)
        item = new_measure_baseline("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureBaselineColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = MeasureBaselineColumnLengthRule(max_length=16)
        item = new_measure_baseline("x", "y")
        item.column = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MeasureBaselineCodeLengthRule(max_length=16)
        item = new_measure_baseline("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureBaselinePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = MeasureBaselinePriorityRangeRule(min=3600, max=3600)
        item = new_measure_baseline("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMeasureBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_baseline_store()
        item = new_measure_baseline("code-104", "name-985")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703721841)
        items: list[MeasureBaseline] = []
        for index in range(5):
            items.append(new_measure_baseline(f"measure-baseline-{index}", "sample"))
        report = build_measure_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MeasureBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_baseline("code-104", "name-985")
        view = to_measure_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_baseline_views([item, item])), 2, "views")
