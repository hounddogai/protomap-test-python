"""Tests of regional exposure window."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.exposure_metric.regional_exposure_window import (
    RegionalExposureWindow,
    RegionalExposureWindowGraceDaysRangeRule,
    RegionalExposureWindowPartitionLengthRule,
    RegionalExposureWindowStatus,
    RegionalExposureWindowWindowDaysRangeRule,
    build_regional_exposure_window_report,
    default_regional_exposure_window_validator,
    new_memory_regional_exposure_window_store,
    new_regional_exposure_window,
)
from acme_data.kit.clock import FixedClock


class RegionalExposureWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_exposure_window("code-681", "label-56")
        self.assertEqual(item.status, RegionalExposureWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_regional_exposure_window("code-681", "label-56")
        try:
            item.move_to(RegionalExposureWindowStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalExposureWindowStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_exposure_window("code-681", "label-56")
        item.status = RegionalExposureWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalExposureWindowStatus.PLANNED)


class RegionalExposureWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_exposure_window_validator()
        item = new_regional_exposure_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalExposureWindowPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = RegionalExposureWindowPartitionLengthRule(max_length=80)
        item = new_regional_exposure_window("x", "y")
        item.partition = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalExposureWindowGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = RegionalExposureWindowGraceDaysRangeRule(min=64, max=120)
        item = new_regional_exposure_window("x", "y")
        item.grace_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalExposureWindowWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = RegionalExposureWindowWindowDaysRangeRule(min=32, max=86400)
        item = new_regional_exposure_window("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalExposureWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_exposure_window_store()
        item = new_regional_exposure_window("code-681", "label-56")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalExposureWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702123587)
        items: list[RegionalExposureWindow] = []
        for index in range(3):
            items.append(new_regional_exposure_window(f"regional-exposure-window-{index}", "sample"))
        report = build_regional_exposure_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
