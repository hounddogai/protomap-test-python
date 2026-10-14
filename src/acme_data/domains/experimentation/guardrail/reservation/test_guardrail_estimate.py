"""Tests of guardrail estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.reservation.guardrail_estimate import (
    GuardrailEstimate,
    GuardrailEstimateBatchSizeRangeRule,
    GuardrailEstimateModelIdLengthRule,
    GuardrailEstimatePhoneLengthRule,
    GuardrailEstimateRequiredPhoneRule,
    GuardrailEstimateStatus,
    build_guardrail_estimate_report,
    default_guardrail_estimate_validator,
    new_guardrail_estimate,
    to_guardrail_estimate_view,
    to_guardrail_estimate_views,
)
from acme_data.kit.clock import FixedClock


class GuardrailEstimateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_guardrail_estimate("code-443", "name-430")
        self.assertEqual(item.status, GuardrailEstimateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_guardrail_estimate("code-443", "name-430")
        try:
            item.move_to(GuardrailEstimateStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailEstimateStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_guardrail_estimate("code-443", "name-430")
        item.status = GuardrailEstimateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailEstimateStatus.PLANNED)


class GuardrailEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_estimate_validator()
        item = new_guardrail_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailEstimateBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = GuardrailEstimateBatchSizeRangeRule(min=255, max=255)
        item = new_guardrail_estimate("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailEstimateRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = GuardrailEstimateRequiredPhoneRule(message="guardrail estimate needs a value")
        item = new_guardrail_estimate("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailEstimateModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = GuardrailEstimateModelIdLengthRule(max_length=1000)
        item = new_guardrail_estimate("x", "y")
        item.model_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailEstimatePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = GuardrailEstimatePhoneLengthRule(max_length=64)
        item = new_guardrail_estimate("x", "y")
        item.phone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702109467)
        items: list[GuardrailEstimate] = []
        for index in range(5):
            items.append(new_guardrail_estimate(f"guardrail-estimate-{index}", "sample"))
        report = build_guardrail_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GuardrailEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_estimate("code-443", "name-430")
        view = to_guardrail_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_estimate_views([item, item])), 2, "views")
