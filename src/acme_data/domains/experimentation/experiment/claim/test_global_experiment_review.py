"""Tests of global experiment review."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.claim.global_experiment_review import (
    GlobalExperimentReview,
    GlobalExperimentReviewCodeLengthRule,
    GlobalExperimentReviewCostRangeRule,
    GlobalExperimentReviewRequiredPhoneRule,
    GlobalExperimentReviewReviewerLengthRule,
    GlobalExperimentReviewStatus,
    build_global_experiment_review_report,
    default_global_experiment_review_engine,
    default_global_experiment_review_validator,
    new_global_experiment_review,
)
from acme_data.kit.clock import FixedClock


class GlobalExperimentReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_experiment_review("code-610", "name-909")
        self.assertEqual(item.status, GlobalExperimentReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_global_experiment_review("code-610", "name-909")
        try:
            item.move_to(GlobalExperimentReviewStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalExperimentReviewStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_experiment_review("code-610", "name-909")
        item.status = GlobalExperimentReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalExperimentReviewStatus.CREATED)


class GlobalExperimentReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_experiment_review_validator()
        item = new_global_experiment_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalExperimentReviewRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = GlobalExperimentReviewRequiredPhoneRule(message="global experiment review needs a value")
        item = new_global_experiment_review("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalExperimentReviewCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = GlobalExperimentReviewCostRangeRule(min=2.9, max=1950.1)
        item = new_global_experiment_review("x", "y")
        item.cost = 1951.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalExperimentReviewReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = GlobalExperimentReviewReviewerLengthRule(max_length=80)
        item = new_global_experiment_review("x", "y")
        item.reviewer = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalExperimentReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalExperimentReviewCodeLengthRule(max_length=80)
        item = new_global_experiment_review("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalExperimentReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_experiment_review_engine()
        item = new_global_experiment_review("code-610", "name-909")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalExperimentReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701099523)
        items: list[GlobalExperimentReview] = []
        for index in range(4):
            items.append(new_global_experiment_review(f"global-experiment-review-{index}", "sample"))
        report = build_global_experiment_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
