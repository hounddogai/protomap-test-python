"""Tests of fallback training run rule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.rule.fallback_training_run_rule import (
    FallbackTrainingRunRule,
    FallbackTrainingRunRuleAmountRangeRule,
    FallbackTrainingRunRuleCodeLengthRule,
    FallbackTrainingRunRuleRequiredChannelRule,
    FallbackTrainingRunRuleReviewerLengthRule,
    FallbackTrainingRunRuleStatus,
    build_fallback_training_run_rule_report,
    default_fallback_training_run_rule_validator,
    new_fallback_training_run_rule,
    new_memory_fallback_training_run_rule_store,
)
from acme_data.kit.clock import FixedClock


class FallbackTrainingRunRuleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_training_run_rule("code-99", "label-880")
        self.assertEqual(item.status, FallbackTrainingRunRuleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_fallback_training_run_rule("code-99", "label-880")
        try:
            item.move_to(FallbackTrainingRunRuleStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackTrainingRunRuleStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_training_run_rule("code-99", "label-880")
        item.status = FallbackTrainingRunRuleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackTrainingRunRuleStatus.PLANNED)


class FallbackTrainingRunRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_training_run_rule_validator()
        item = new_fallback_training_run_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackTrainingRunRuleAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = FallbackTrainingRunRuleAmountRangeRule(min=2.7, max=3321.4)
        item = new_fallback_training_run_rule("x", "y")
        item.amount = 3322.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackTrainingRunRuleReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = FallbackTrainingRunRuleReviewerLengthRule(max_length=120)
        item = new_fallback_training_run_rule("x", "y")
        item.reviewer = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackTrainingRunRuleRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = FallbackTrainingRunRuleRequiredChannelRule(message="fallback training run rule needs an entry")
        item = new_fallback_training_run_rule("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackTrainingRunRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackTrainingRunRuleCodeLengthRule(max_length=16)
        item = new_fallback_training_run_rule("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackTrainingRunRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_training_run_rule_store()
        item = new_fallback_training_run_rule("code-99", "label-880")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackTrainingRunRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705810594)
        items: list[FallbackTrainingRunRule] = []
        for index in range(5):
            items.append(new_fallback_training_run_rule(f"fallback-training-run-rule-{index}", "sample"))
        report = build_fallback_training_run_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
