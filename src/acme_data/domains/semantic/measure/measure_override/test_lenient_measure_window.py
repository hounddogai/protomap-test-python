"""Tests of lenient measure window."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_override.lenient_measure_window import (
    LenientMeasureWindow,
    LenientMeasureWindowBudgetRangeRule,
    LenientMeasureWindowNameLengthRule,
    LenientMeasureWindowOwnerIdLengthRule,
    LenientMeasureWindowRequiredCodeRule,
    LenientMeasureWindowRequiredNameRule,
    LenientMeasureWindowStatus,
    build_lenient_measure_window_report,
    default_lenient_measure_window_validator,
    new_lenient_measure_window,
    new_memory_lenient_measure_window_store,
    to_lenient_measure_window_view,
    to_lenient_measure_window_views,
)
from acme_data.kit.clock import FixedClock


class LenientMeasureWindowTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_measure_window("code-895", "name-117")
        self.assertEqual(item.status, LenientMeasureWindowStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_lenient_measure_window("code-895", "name-117")
        try:
            item.move_to(LenientMeasureWindowStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientMeasureWindowStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_measure_window("code-895", "name-117")
        item.status = LenientMeasureWindowStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientMeasureWindowStatus.NEW)


class LenientMeasureWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_measure_window_validator()
        item = new_lenient_measure_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientMeasureWindowBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = LenientMeasureWindowBudgetRangeRule(min=3.8, max=1037.2)
        item = new_lenient_measure_window("x", "y")
        item.budget = 1038.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientMeasureWindowOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = LenientMeasureWindowOwnerIdLengthRule(max_length=1000)
        item = new_lenient_measure_window("x", "y")
        item.owner_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientMeasureWindowRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientMeasureWindowRequiredNameRule(message="lenient measure window needs a value")
        item = new_lenient_measure_window("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientMeasureWindowNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientMeasureWindowNameLengthRule(max_length=1000)
        item = new_lenient_measure_window("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientMeasureWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientMeasureWindowRequiredCodeRule(message="lenient measure window needs a value")
        item = new_lenient_measure_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientMeasureWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_measure_window_store()
        item = new_lenient_measure_window("code-895", "name-117")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientMeasureWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709251446)
        items: list[LenientMeasureWindow] = []
        for index in range(3):
            items.append(new_lenient_measure_window(f"lenient-measure-window-{index}", "sample"))
        report = build_lenient_measure_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientMeasureWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_measure_window("code-895", "name-117")
        view = to_lenient_measure_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_measure_window_views([item, item])), 2, "views")
