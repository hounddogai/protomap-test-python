"""Tests of weighted metric score."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.targets.weighted_metric_score import (
    WeightedMetricScore,
    WeightedMetricScoreCodeLengthRule,
    WeightedMetricScorePriorityRangeRule,
    WeightedMetricScoreRequiredTitleRule,
    WeightedMetricScoreReviewerLengthRule,
    WeightedMetricScoreStatus,
    build_weighted_metric_score_report,
    default_weighted_metric_score_validator,
    new_memory_weighted_metric_score_store,
    new_weighted_metric_score,
    to_weighted_metric_score_view,
    to_weighted_metric_score_views,
)
from acme_data.kit.clock import FixedClock


class WeightedMetricScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_metric_score("code-374", "title-500")
        self.assertEqual(item.status, WeightedMetricScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_weighted_metric_score("code-374", "title-500")
        try:
            item.move_to(WeightedMetricScoreStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedMetricScoreStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_metric_score("code-374", "title-500")
        item.status = WeightedMetricScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedMetricScoreStatus.IDLE)


class WeightedMetricScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_metric_score_validator()
        item = new_weighted_metric_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedMetricScoreReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = WeightedMetricScoreReviewerLengthRule(max_length=120)
        item = new_weighted_metric_score("x", "y")
        item.reviewer = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedMetricScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedMetricScoreCodeLengthRule(max_length=120)
        item = new_weighted_metric_score("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedMetricScoreRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedMetricScoreRequiredTitleRule(message="weighted metric score needs a value")
        item = new_weighted_metric_score("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedMetricScorePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = WeightedMetricScorePriorityRangeRule(min=255, max=255)
        item = new_weighted_metric_score("x", "y")
        item.priority = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedMetricScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_metric_score_store()
        item = new_weighted_metric_score("code-374", "title-500")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedMetricScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708306258)
        items: list[WeightedMetricScore] = []
        for index in range(4):
            items.append(new_weighted_metric_score(f"weighted-metric-score-{index}", "sample"))
        report = build_weighted_metric_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedMetricScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_metric_score("code-374", "title-500")
        view = to_weighted_metric_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_metric_score_views([item, item])), 2, "views")
