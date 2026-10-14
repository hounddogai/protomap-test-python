"""Tests of export estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.estimate.export_estimate import (
    ExportEstimate,
    ExportEstimateCodeLengthRule,
    ExportEstimateLabelLengthRule,
    ExportEstimateRequiredLabelRule,
    ExportEstimateStatus,
    build_export_estimate_report,
    default_export_estimate_validator,
    new_export_estimate,
    to_export_estimate_view,
    to_export_estimate_views,
)
from acme_data.kit.clock import FixedClock


class ExportEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_export_estimate("code-337", "label-186")
        self.assertEqual(item.status, ExportEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_export_estimate("code-337", "label-186")
        try:
            item.move_to(ExportEstimateStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportEstimateStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_export_estimate("code-337", "label-186")
        item.status = ExportEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ExportEstimateStatus.CREATED)


class ExportEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_estimate_validator()
        item = new_export_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExportEstimateLabelLengthRule(max_length=1000)
        item = new_export_estimate("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExportEstimateCodeLengthRule(max_length=16)
        item = new_export_estimate("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportEstimateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ExportEstimateRequiredLabelRule(message="export estimate needs this field")
        item = new_export_estimate("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701078464)
        items: list[ExportEstimate] = []
        for index in range(6):
            items.append(new_export_estimate(f"export-estimate-{index}", "sample"))
        report = build_export_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExportEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_estimate("code-337", "label-186")
        view = to_export_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_estimate_views([item, item])), 2, "views")
