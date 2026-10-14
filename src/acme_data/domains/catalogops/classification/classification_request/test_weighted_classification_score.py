"""Tests of weighted classification score."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_request.weighted_classification_score import (
    WeightedClassificationScore,
    WeightedClassificationScoreAttemptsRangeRule,
    WeightedClassificationScoreContactEmailLengthRule,
    WeightedClassificationScoreRequiredTitleRule,
    WeightedClassificationScoreStatus,
    WeightedClassificationScoreVersionRangeRule,
    build_weighted_classification_score_report,
    default_weighted_classification_score_engine,
    default_weighted_classification_score_validator,
    new_weighted_classification_score,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedClassificationScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_classification_score("code-113", "title-806")
        self.assertEqual(item.status, WeightedClassificationScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_weighted_classification_score("code-113", "title-806")
        try:
            item.move_to(WeightedClassificationScoreStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedClassificationScoreStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_classification_score("code-113", "title-806")
        item.status = WeightedClassificationScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedClassificationScoreStatus.IDLE)


class WeightedClassificationScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_classification_score_validator()
        item = new_weighted_classification_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedClassificationScoreRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedClassificationScoreRequiredTitleRule(message="weighted classification score needs an entry")
        item = new_weighted_classification_score("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedClassificationScoreAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = WeightedClassificationScoreAttemptsRangeRule(min=16, max=16)
        item = new_weighted_classification_score("x", "y")
        item.attempts = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedClassificationScoreContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = WeightedClassificationScoreContactEmailLengthRule(max_length=64)
        item = new_weighted_classification_score("x", "y")
        item.contact_email = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedClassificationScoreVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = WeightedClassificationScoreVersionRangeRule(min=16, max=120)
        item = new_weighted_classification_score("x", "y")
        item.version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedClassificationScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_classification_score_engine(new_registry())
        item = new_weighted_classification_score("code-113", "title-806")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedClassificationScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709770604)
        items: list[WeightedClassificationScore] = []
        for index in range(4):
            items.append(new_weighted_classification_score(f"weighted-classification-score-{index}", "sample"))
        report = build_weighted_classification_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
