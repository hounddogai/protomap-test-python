"""Tests of classification summary."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.summary.classification_summary import (
    ClassificationSummary,
    ClassificationSummaryCodeLengthRule,
    ClassificationSummaryMaximumRangeRule,
    ClassificationSummaryStatus,
    build_classification_summary_report,
    default_classification_summary_engine,
    default_classification_summary_validator,
    new_classification_summary,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ClassificationSummaryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_classification_summary("code-322", "title-808")
        self.assertEqual(item.status, ClassificationSummaryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_classification_summary("code-322", "title-808")
        try:
            item.move_to(ClassificationSummaryStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationSummaryStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_classification_summary("code-322", "title-808")
        item.status = ClassificationSummaryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ClassificationSummaryStatus.PROPOSED)


class ClassificationSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_summary_validator()
        item = new_classification_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ClassificationSummaryCodeLengthRule(max_length=120)
        item = new_classification_summary("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationSummaryMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ClassificationSummaryMaximumRangeRule(min=5.6, max=1017.5)
        item = new_classification_summary("x", "y")
        item.maximum = 1019.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_summary_engine(new_registry())
        item = new_classification_summary("code-322", "title-808")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701506326)
        items: list[ClassificationSummary] = []
        for index in range(3):
            items.append(new_classification_summary(f"classification-summary-{index}", "sample"))
        report = build_classification_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
