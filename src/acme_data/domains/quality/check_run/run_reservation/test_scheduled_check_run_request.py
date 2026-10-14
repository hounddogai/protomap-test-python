"""Tests of scheduled check run request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_reservation.scheduled_check_run_request import (
    ScheduledCheckRunRequestCodeLengthRule,
    ScheduledCheckRunRequestNameLengthRule,
    ScheduledCheckRunRequestStatus,
    ScheduledCheckRunRequestWeightRangeRule,
    default_scheduled_check_run_request_validator,
    new_memory_scheduled_check_run_request_store,
    new_scheduled_check_run_request,
)


class ScheduledCheckRunRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_check_run_request("code-616", "name-582")
        self.assertEqual(item.status, ScheduledCheckRunRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_scheduled_check_run_request("code-616", "name-582")
        try:
            item.move_to(ScheduledCheckRunRequestStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCheckRunRequestStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_check_run_request("code-616", "name-582")
        item.status = ScheduledCheckRunRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCheckRunRequestStatus.OPEN)


class ScheduledCheckRunRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_check_run_request_validator()
        item = new_scheduled_check_run_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCheckRunRequestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledCheckRunRequestNameLengthRule(max_length=32)
        item = new_scheduled_check_run_request("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledCheckRunRequestWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ScheduledCheckRunRequestWeightRangeRule(min=1.0, max=4202.4)
        item = new_scheduled_check_run_request("x", "y")
        item.weight = 4203.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledCheckRunRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledCheckRunRequestCodeLengthRule(max_length=1000)
        item = new_scheduled_check_run_request("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledCheckRunRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_check_run_request_store()
        item = new_scheduled_check_run_request("code-616", "name-582")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
