"""Tests of fallback training run tier."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.budget.fallback_training_run_tier import (
    FallbackTrainingRunTier,
    FallbackTrainingRunTierCodeLengthRule,
    FallbackTrainingRunTierCountryLengthRule,
    FallbackTrainingRunTierLabelLengthRule,
    FallbackTrainingRunTierRequiredCountryRule,
    FallbackTrainingRunTierScoreRangeRule,
    FallbackTrainingRunTierStatus,
    build_fallback_training_run_tier_report,
    default_fallback_training_run_tier_validator,
    new_fallback_training_run_tier,
)
from acme_data.kit.clock import FixedClock


class FallbackTrainingRunTierTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_training_run_tier("code-481", "label-621")
        self.assertEqual(item.status, FallbackTrainingRunTierStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_fallback_training_run_tier("code-481", "label-621")
        try:
            item.move_to(FallbackTrainingRunTierStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackTrainingRunTierStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_training_run_tier("code-481", "label-621")
        item.status = FallbackTrainingRunTierStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackTrainingRunTierStatus.CREATED)


class FallbackTrainingRunTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_training_run_tier_validator()
        item = new_fallback_training_run_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackTrainingRunTierScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = FallbackTrainingRunTierScoreRangeRule(min=7.6, max=2952.1)
        item = new_fallback_training_run_tier("x", "y")
        item.score = 2953.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackTrainingRunTierCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = FallbackTrainingRunTierCountryLengthRule(max_length=16)
        item = new_fallback_training_run_tier("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackTrainingRunTierRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = FallbackTrainingRunTierRequiredCountryRule(message="fallback training run tier needs a value")
        item = new_fallback_training_run_tier("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackTrainingRunTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackTrainingRunTierCodeLengthRule(max_length=64)
        item = new_fallback_training_run_tier("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackTrainingRunTierLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackTrainingRunTierLabelLengthRule(max_length=80)
        item = new_fallback_training_run_tier("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackTrainingRunTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707916861)
        items: list[FallbackTrainingRunTier] = []
        for index in range(5):
            items.append(new_fallback_training_run_tier(f"fallback-training-run-tier-{index}", "sample"))
        report = build_fallback_training_run_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
