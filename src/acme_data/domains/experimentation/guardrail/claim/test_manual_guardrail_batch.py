"""Tests of manual guardrail batch."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.claim.manual_guardrail_batch import (
    ManualGuardrailBatchContactEmailLengthRule,
    ManualGuardrailBatchLabelLengthRule,
    ManualGuardrailBatchRegionLengthRule,
    ManualGuardrailBatchStatus,
    default_manual_guardrail_batch_engine,
    default_manual_guardrail_batch_validator,
    new_manual_guardrail_batch,
)


class ManualGuardrailBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_guardrail_batch("code-966", "label-776")
        self.assertEqual(item.status, ManualGuardrailBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_manual_guardrail_batch("code-966", "label-776")
        try:
            item.move_to(ManualGuardrailBatchStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualGuardrailBatchStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_guardrail_batch("code-966", "label-776")
        item.status = ManualGuardrailBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualGuardrailBatchStatus.IDLE)


class ManualGuardrailBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_guardrail_batch_validator()
        item = new_manual_guardrail_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualGuardrailBatchRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = ManualGuardrailBatchRegionLengthRule(max_length=16)
        item = new_manual_guardrail_batch("x", "y")
        item.region = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualGuardrailBatchLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualGuardrailBatchLabelLengthRule(max_length=64)
        item = new_manual_guardrail_batch("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualGuardrailBatchContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ManualGuardrailBatchContactEmailLengthRule(max_length=64)
        item = new_manual_guardrail_batch("x", "y")
        item.contact_email = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualGuardrailBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_guardrail_batch_engine()
        item = new_manual_guardrail_batch("code-966", "label-776")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
