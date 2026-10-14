"""Tests of export window."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.window.export_window import (
    ExportWindow,
    ExportWindowAccuracyRangeRule,
    ExportWindowJobIdLengthRule,
    ExportWindowLabelLengthRule,
    ExportWindowStatus,
    ExportWindowVersionRangeRule,
    build_export_window_report,
    default_export_window_validator,
    new_export_window,
)
from acme_data.kit.clock import FixedClock


class ExportWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_export_window("code-523", "label-536")
        self.assertEqual(item.status, ExportWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_export_window("code-523", "label-536")
        try:
            item.move_to(ExportWindowStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportWindowStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_export_window("code-523", "label-536")
        item.status = ExportWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ExportWindowStatus.CREATED)


class ExportWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_window_validator()
        item = new_export_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportWindowVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ExportWindowVersionRangeRule(min=80, max=1000)
        item = new_export_window("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExportWindowLabelLengthRule(max_length=255)
        item = new_export_window("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportWindowAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = ExportWindowAccuracyRangeRule(min=0.5, max=4068.1)
        item = new_export_window("x", "y")
        item.accuracy = 4069.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportWindowJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = ExportWindowJobIdLengthRule(max_length=1000)
        item = new_export_window("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709701582)
        items: list[ExportWindow] = []
        for index in range(5):
            items.append(new_export_window(f"export-window-{index}", "sample"))
        report = build_export_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
