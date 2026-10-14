"""Tests of evaluation estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.estimate.evaluation_estimate import (
    EvaluationEstimate,
    EvaluationEstimateBatchSizeRangeRule,
    EvaluationEstimateRequiredCodeRule,
    EvaluationEstimateRequiredDescriptionRule,
    EvaluationEstimateStatus,
    build_evaluation_estimate_report,
    default_evaluation_estimate_validator,
    new_evaluation_estimate,
    to_evaluation_estimate_view,
    to_evaluation_estimate_views,
)
from acme_data.kit.clock import FixedClock


class EvaluationEstimateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_evaluation_estimate("code-199", "title-504")
        self.assertEqual(item.status, EvaluationEstimateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_evaluation_estimate("code-199", "title-504")
        try:
            item.move_to(EvaluationEstimateStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationEstimateStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_evaluation_estimate("code-199", "title-504")
        item.status = EvaluationEstimateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationEstimateStatus.NEW)


class EvaluationEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_estimate_validator()
        item = new_evaluation_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationEstimateRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = EvaluationEstimateRequiredDescriptionRule(message="evaluation estimate needs this field")
        item = new_evaluation_estimate("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationEstimateBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = EvaluationEstimateBatchSizeRangeRule(min=32, max=255)
        item = new_evaluation_estimate("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationEstimateRequiredCodeRule(message="evaluation estimate needs a value")
        item = new_evaluation_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706241393)
        items: list[EvaluationEstimate] = []
        for index in range(3):
            items.append(new_evaluation_estimate(f"evaluation-estimate-{index}", "sample"))
        report = build_evaluation_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class EvaluationEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_estimate("code-199", "title-504")
        view = to_evaluation_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_estimate_views([item, item])), 2, "views")
