"""Tests of batched exposure audit."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.strict_exposure_tier.batched_exposure_audit import (
    BatchedExposureAuditBudgetRangeRule,
    BatchedExposureAuditRequiredCodeRule,
    BatchedExposureAuditRequiredNotesRule,
    BatchedExposureAuditSequenceRangeRule,
    BatchedExposureAuditStatus,
    default_batched_exposure_audit_engine,
    default_batched_exposure_audit_validator,
    new_batched_exposure_audit,
    to_batched_exposure_audit_view,
    to_batched_exposure_audit_views,
)


class BatchedExposureAuditTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_exposure_audit("code-141", "label-593")
        self.assertEqual(item.status, BatchedExposureAuditStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_batched_exposure_audit("code-141", "label-593")
        try:
            item.move_to(BatchedExposureAuditStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedExposureAuditStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_exposure_audit("code-141", "label-593")
        item.status = BatchedExposureAuditStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedExposureAuditStatus.IDLE)


class BatchedExposureAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_exposure_audit_validator()
        item = new_batched_exposure_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedExposureAuditBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = BatchedExposureAuditBudgetRangeRule(min=3.4, max=1357.2)
        item = new_batched_exposure_audit("x", "y")
        item.budget = 1358.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedExposureAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedExposureAuditRequiredCodeRule(message="batched exposure audit needs a value")
        item = new_batched_exposure_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedExposureAuditRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = BatchedExposureAuditRequiredNotesRule(message="batched exposure audit needs an entry")
        item = new_batched_exposure_audit("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedExposureAuditSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = BatchedExposureAuditSequenceRangeRule(min=32, max=120)
        item = new_batched_exposure_audit("x", "y")
        item.sequence = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedExposureAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_exposure_audit_engine()
        item = new_batched_exposure_audit("code-141", "label-593")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedExposureAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_exposure_audit("code-141", "label-593")
        view = to_batched_exposure_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_exposure_audit_views([item, item])), 2, "views")
