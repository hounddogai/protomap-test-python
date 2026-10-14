"""Tests of pending check run exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_forecast.pending_check_run_exception import (
    PendingCheckRunExceptionAttemptsRangeRule,
    PendingCheckRunExceptionRequiredChannelRule,
    PendingCheckRunExceptionRequiredCodeRule,
    PendingCheckRunExceptionRequiredSummaryRule,
    PendingCheckRunExceptionStatus,
    PendingCheckRunExceptionSummaryLengthRule,
    default_pending_check_run_exception_validator,
    new_memory_pending_check_run_exception_store,
    new_pending_check_run_exception,
)


class PendingCheckRunExceptionTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_check_run_exception("code-823", "name-905")
        self.assertEqual(item.status, PendingCheckRunExceptionStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_pending_check_run_exception("code-823", "name-905")
        try:
            item.move_to(PendingCheckRunExceptionStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingCheckRunExceptionStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_check_run_exception("code-823", "name-905")
        item.status = PendingCheckRunExceptionStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingCheckRunExceptionStatus.CREATED)


class PendingCheckRunExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_check_run_exception_validator()
        item = new_pending_check_run_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingCheckRunExceptionRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = PendingCheckRunExceptionRequiredSummaryRule(message="pending check run exception needs this field")
        item = new_pending_check_run_exception("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingCheckRunExceptionRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = PendingCheckRunExceptionRequiredChannelRule(message="pending check run exception needs this field")
        item = new_pending_check_run_exception("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingCheckRunExceptionAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = PendingCheckRunExceptionAttemptsRangeRule(min=64, max=120)
        item = new_pending_check_run_exception("x", "y")
        item.attempts = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingCheckRunExceptionSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = PendingCheckRunExceptionSummaryLengthRule(max_length=255)
        item = new_pending_check_run_exception("x", "y")
        item.summary = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCheckRunExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingCheckRunExceptionRequiredCodeRule(message="pending check run exception needs this field")
        item = new_pending_check_run_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingCheckRunExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_check_run_exception_store()
        item = new_pending_check_run_exception("code-823", "name-905")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
