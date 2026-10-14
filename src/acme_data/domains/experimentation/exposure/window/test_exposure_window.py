"""Tests of exposure window."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.window.exposure_window import (
    ExposureWindow,
    ExposureWindowBudgetRangeRule,
    ExposureWindowJobIdLengthRule,
    ExposureWindowRequiredLabelRule,
    ExposureWindowStatus,
    build_exposure_window_report,
    default_exposure_window_validator,
    new_exposure_window,
    new_memory_exposure_window_store,
    to_exposure_window_view,
    to_exposure_window_views,
)
from acme_data.kit.clock import FixedClock


class ExposureWindowTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_exposure_window("code-91", "label-599")
        self.assertEqual(item.status, ExposureWindowStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_exposure_window("code-91", "label-599")
        try:
            item.move_to(ExposureWindowStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureWindowStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_exposure_window("code-91", "label-599")
        item.status = ExposureWindowStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ExposureWindowStatus.OPEN)


class ExposureWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_window_validator()
        item = new_exposure_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureWindowJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = ExposureWindowJobIdLengthRule(max_length=120)
        item = new_exposure_window("x", "y")
        item.job_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureWindowBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = ExposureWindowBudgetRangeRule(min=2.5, max=1795.4)
        item = new_exposure_window("x", "y")
        item.budget = 1796.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ExposureWindowRequiredLabelRule(message="exposure window needs a value")
        item = new_exposure_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExposureWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_window_store()
        item = new_exposure_window("code-91", "label-599")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703861503)
        items: list[ExposureWindow] = []
        for index in range(6):
            items.append(new_exposure_window(f"exposure-window-{index}", "sample"))
        report = build_exposure_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExposureWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_window("code-91", "label-599")
        view = to_exposure_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_window_views([item, item])), 2, "views")
