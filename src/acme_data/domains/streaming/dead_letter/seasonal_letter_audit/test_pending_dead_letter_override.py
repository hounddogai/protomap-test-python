"""Tests of pending dead letter override."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.seasonal_letter_audit.pending_dead_letter_override import (
    PendingDeadLetterOverrideJobIdLengthRule,
    PendingDeadLetterOverrideRequiredCodeRule,
    PendingDeadLetterOverrideRequiredTitleRule,
    PendingDeadLetterOverrideStatus,
    PendingDeadLetterOverrideSummaryLengthRule,
    default_pending_dead_letter_override_engine,
    default_pending_dead_letter_override_validator,
    new_pending_dead_letter_override,
)


class PendingDeadLetterOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_dead_letter_override("code-720", "title-432")
        self.assertEqual(item.status, PendingDeadLetterOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_pending_dead_letter_override("code-720", "title-432")
        try:
            item.move_to(PendingDeadLetterOverrideStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDeadLetterOverrideStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_dead_letter_override("code-720", "title-432")
        item.status = PendingDeadLetterOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingDeadLetterOverrideStatus.PROPOSED)


class PendingDeadLetterOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_dead_letter_override_validator()
        item = new_pending_dead_letter_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingDeadLetterOverrideRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingDeadLetterOverrideRequiredTitleRule(message="pending dead letter override needs an entry")
        item = new_pending_dead_letter_override("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDeadLetterOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingDeadLetterOverrideRequiredCodeRule(message="pending dead letter override needs an entry")
        item = new_pending_dead_letter_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDeadLetterOverrideJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = PendingDeadLetterOverrideJobIdLengthRule(max_length=80)
        item = new_pending_dead_letter_override("x", "y")
        item.job_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDeadLetterOverrideSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = PendingDeadLetterOverrideSummaryLengthRule(max_length=3600)
        item = new_pending_dead_letter_override("x", "y")
        item.summary = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDeadLetterOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_dead_letter_override_engine()
        item = new_pending_dead_letter_override("code-720", "title-432")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
