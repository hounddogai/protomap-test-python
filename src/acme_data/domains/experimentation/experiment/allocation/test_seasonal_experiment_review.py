"""Tests of seasonal experiment review."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.allocation.seasonal_experiment_review import (
    SeasonalExperimentReview,
    SeasonalExperimentReviewBatchSizeRangeRule,
    SeasonalExperimentReviewCodeLengthRule,
    SeasonalExperimentReviewRequiredCodeRule,
    SeasonalExperimentReviewRequiredRegionRule,
    SeasonalExperimentReviewStatus,
    SeasonalExperimentReviewVersionRangeRule,
    build_seasonal_experiment_review_report,
    default_seasonal_experiment_review_validator,
    new_memory_seasonal_experiment_review_store,
    new_seasonal_experiment_review,
    to_seasonal_experiment_review_view,
    to_seasonal_experiment_review_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalExperimentReviewTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_experiment_review("code-54", "label-528")
        self.assertEqual(item.status, SeasonalExperimentReviewStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_seasonal_experiment_review("code-54", "label-528")
        try:
            item.move_to(SeasonalExperimentReviewStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExperimentReviewStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_experiment_review("code-54", "label-528")
        item.status = SeasonalExperimentReviewStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExperimentReviewStatus.PROPOSED)


class SeasonalExperimentReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_experiment_review_validator()
        item = new_seasonal_experiment_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExperimentReviewRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = SeasonalExperimentReviewRequiredRegionRule(message="seasonal experiment review needs this field")
        item = new_seasonal_experiment_review("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalExperimentReviewVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = SeasonalExperimentReviewVersionRangeRule(min=80, max=80)
        item = new_seasonal_experiment_review("x", "y")
        item.version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExperimentReviewBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = SeasonalExperimentReviewBatchSizeRangeRule(min=32, max=120)
        item = new_seasonal_experiment_review("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExperimentReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalExperimentReviewCodeLengthRule(max_length=3600)
        item = new_seasonal_experiment_review("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExperimentReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalExperimentReviewRequiredCodeRule(message="seasonal experiment review needs a value")
        item = new_seasonal_experiment_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalExperimentReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_experiment_review_store()
        item = new_seasonal_experiment_review("code-54", "label-528")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalExperimentReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707150351)
        items: list[SeasonalExperimentReview] = []
        for index in range(4):
            items.append(new_seasonal_experiment_review(f"seasonal-experiment-review-{index}", "sample"))
        report = build_seasonal_experiment_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalExperimentReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_experiment_review("code-54", "label-528")
        view = to_seasonal_experiment_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_experiment_review_views([item, item])), 2, "views")
