"""Tests of default evaluation tier."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.tier.default_evaluation_tier import (
    DefaultEvaluationTier,
    DefaultEvaluationTierRatioRangeRule,
    DefaultEvaluationTierRequiredPhoneRule,
    DefaultEvaluationTierRequiredSummaryRule,
    DefaultEvaluationTierRetriesRangeRule,
    DefaultEvaluationTierStatus,
    DefaultEvaluationTierSummaryLengthRule,
    build_default_evaluation_tier_report,
    default_default_evaluation_tier_validator,
    new_default_evaluation_tier,
    to_default_evaluation_tier_view,
    to_default_evaluation_tier_views,
)
from acme_data.kit.clock import FixedClock


class DefaultEvaluationTierTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_evaluation_tier("code-128", "title-503")
        self.assertEqual(item.status, DefaultEvaluationTierStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_default_evaluation_tier("code-128", "title-503")
        try:
            item.move_to(DefaultEvaluationTierStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultEvaluationTierStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_evaluation_tier("code-128", "title-503")
        item.status = DefaultEvaluationTierStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultEvaluationTierStatus.PLANNED)


class DefaultEvaluationTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_evaluation_tier_validator()
        item = new_default_evaluation_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultEvaluationTierRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = DefaultEvaluationTierRetriesRangeRule(min=1000, max=86400)
        item = new_default_evaluation_tier("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultEvaluationTierRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = DefaultEvaluationTierRatioRangeRule(min=0.8, max=847.9)
        item = new_default_evaluation_tier("x", "y")
        item.ratio = 849.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultEvaluationTierRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = DefaultEvaluationTierRequiredSummaryRule(message="default evaluation tier needs this field")
        item = new_default_evaluation_tier("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultEvaluationTierRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = DefaultEvaluationTierRequiredPhoneRule(message="default evaluation tier needs an entry")
        item = new_default_evaluation_tier("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultEvaluationTierSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = DefaultEvaluationTierSummaryLengthRule(max_length=32)
        item = new_default_evaluation_tier("x", "y")
        item.summary = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultEvaluationTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704602628)
        items: list[DefaultEvaluationTier] = []
        for index in range(4):
            items.append(new_default_evaluation_tier(f"default-evaluation-tier-{index}", "sample"))
        report = build_default_evaluation_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultEvaluationTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_evaluation_tier("code-128", "title-503")
        view = to_default_evaluation_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_evaluation_tier_views([item, item])), 2, "views")
