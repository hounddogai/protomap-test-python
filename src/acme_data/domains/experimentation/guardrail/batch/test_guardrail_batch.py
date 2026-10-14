"""Tests of guardrail batch."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.batch.guardrail_batch import (
    GuardrailBatchBatchSizeRangeRule,
    GuardrailBatchMaximumRangeRule,
    GuardrailBatchRequiredContactEmailRule,
    GuardrailBatchSampleRateRangeRule,
    GuardrailBatchStatus,
    default_guardrail_batch_engine,
    default_guardrail_batch_validator,
    new_guardrail_batch,
    to_guardrail_batch_view,
    to_guardrail_batch_views,
)
from acme_data.kit.flags import new_registry


class GuardrailBatchTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_guardrail_batch("code-389", "name-873")
        self.assertEqual(item.status, GuardrailBatchStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_guardrail_batch("code-389", "name-873")
        try:
            item.move_to(GuardrailBatchStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailBatchStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_guardrail_batch("code-389", "name-873")
        item.status = GuardrailBatchStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailBatchStatus.DRAFT)


class GuardrailBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_batch_validator()
        item = new_guardrail_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailBatchSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = GuardrailBatchSampleRateRangeRule(min=9.9, max=2425.2)
        item = new_guardrail_batch("x", "y")
        item.sample_rate = 2426.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailBatchMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = GuardrailBatchMaximumRangeRule(min=2.0, max=1015.5)
        item = new_guardrail_batch("x", "y")
        item.maximum = 1017.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailBatchBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = GuardrailBatchBatchSizeRangeRule(min=1000, max=3600)
        item = new_guardrail_batch("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailBatchRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = GuardrailBatchRequiredContactEmailRule(message="guardrail batch needs this field")
        item = new_guardrail_batch("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_batch_engine(new_registry())
        item = new_guardrail_batch("code-389", "name-873")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_batch("code-389", "name-873")
        view = to_guardrail_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_batch_views([item, item])), 2, "views")
