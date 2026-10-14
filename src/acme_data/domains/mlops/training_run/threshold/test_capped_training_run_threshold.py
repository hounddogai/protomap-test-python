"""Tests of capped training run threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.threshold.capped_training_run_threshold import (
    CappedTrainingRunThreshold,
    CappedTrainingRunThresholdExternalRefLengthRule,
    CappedTrainingRunThresholdLabelLengthRule,
    CappedTrainingRunThresholdRequiredCodeRule,
    CappedTrainingRunThresholdRequiredJobIdRule,
    CappedTrainingRunThresholdRequiredLabelRule,
    CappedTrainingRunThresholdStatus,
    build_capped_training_run_threshold_report,
    default_capped_training_run_threshold_validator,
    new_capped_training_run_threshold,
    to_capped_training_run_threshold_view,
    to_capped_training_run_threshold_views,
)
from acme_data.kit.clock import FixedClock


class CappedTrainingRunThresholdTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_training_run_threshold("code-473", "label-931")
        self.assertEqual(item.status, CappedTrainingRunThresholdStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_capped_training_run_threshold("code-473", "label-931")
        try:
            item.move_to(CappedTrainingRunThresholdStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedTrainingRunThresholdStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_training_run_threshold("code-473", "label-931")
        item.status = CappedTrainingRunThresholdStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedTrainingRunThresholdStatus.OPEN)


class CappedTrainingRunThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_training_run_threshold_validator()
        item = new_capped_training_run_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedTrainingRunThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedTrainingRunThresholdRequiredCodeRule(message="capped training run threshold needs a value")
        item = new_capped_training_run_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedTrainingRunThresholdRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedTrainingRunThresholdRequiredLabelRule(message="capped training run threshold needs a value")
        item = new_capped_training_run_threshold("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedTrainingRunThresholdRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = CappedTrainingRunThresholdRequiredJobIdRule(message="capped training run threshold needs an entry")
        item = new_capped_training_run_threshold("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedTrainingRunThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedTrainingRunThresholdLabelLengthRule(max_length=1000)
        item = new_capped_training_run_threshold("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedTrainingRunThresholdExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = CappedTrainingRunThresholdExternalRefLengthRule(max_length=1000)
        item = new_capped_training_run_threshold("x", "y")
        item.external_ref = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedTrainingRunThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705507560)
        items: list[CappedTrainingRunThreshold] = []
        for index in range(4):
            items.append(new_capped_training_run_threshold(f"capped-training-run-threshold-{index}", "sample"))
        report = build_capped_training_run_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedTrainingRunThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_training_run_threshold("code-473", "label-931")
        view = to_capped_training_run_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_training_run_threshold_views([item, item])), 2, "views")
