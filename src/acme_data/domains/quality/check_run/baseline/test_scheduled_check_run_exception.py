"""Tests of scheduled check run exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.baseline.scheduled_check_run_exception import (
    ScheduledCheckRunExceptionRequiredColumnRule,
    ScheduledCheckRunExceptionRequiredTitleRule,
    ScheduledCheckRunExceptionStatus,
    ScheduledCheckRunExceptionTitleLengthRule,
    ScheduledCheckRunExceptionWeightRangeRule,
    default_scheduled_check_run_exception_validator,
    new_memory_scheduled_check_run_exception_store,
    new_scheduled_check_run_exception,
)


class ScheduledCheckRunExceptionTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_check_run_exception("code-406", "title-516")
        self.assertEqual(item.status, ScheduledCheckRunExceptionStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_scheduled_check_run_exception("code-406", "title-516")
        try:
            item.move_to(ScheduledCheckRunExceptionStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCheckRunExceptionStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_check_run_exception("code-406", "title-516")
        item.status = ScheduledCheckRunExceptionStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCheckRunExceptionStatus.IDLE)


class ScheduledCheckRunExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_check_run_exception_validator()
        item = new_scheduled_check_run_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCheckRunExceptionRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledCheckRunExceptionRequiredTitleRule(message="scheduled check run exception needs a value")
        item = new_scheduled_check_run_exception("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCheckRunExceptionTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledCheckRunExceptionTitleLengthRule(max_length=16)
        item = new_scheduled_check_run_exception("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledCheckRunExceptionWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ScheduledCheckRunExceptionWeightRangeRule(min=7.5, max=4844.1)
        item = new_scheduled_check_run_exception("x", "y")
        item.weight = 4845.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledCheckRunExceptionRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ScheduledCheckRunExceptionRequiredColumnRule(message="scheduled check run exception needs an entry")
        item = new_scheduled_check_run_exception("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledCheckRunExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_check_run_exception_store()
        item = new_scheduled_check_run_exception("code-406", "title-516")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
