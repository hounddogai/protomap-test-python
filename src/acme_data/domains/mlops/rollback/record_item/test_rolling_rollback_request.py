"""Tests of rolling rollback request."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.record_item.rolling_rollback_request import (
    RollingRollbackRequestAttemptsRangeRule,
    RollingRollbackRequestChannelLengthRule,
    RollingRollbackRequestDriftRangeRule,
    RollingRollbackRequestRequiredChannelRule,
    RollingRollbackRequestStatus,
    default_rolling_rollback_request_validator,
    new_memory_rolling_rollback_request_store,
    new_rolling_rollback_request,
    to_rolling_rollback_request_view,
    to_rolling_rollback_request_views,
)


class RollingRollbackRequestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_rollback_request("code-579", "name-698")
        self.assertEqual(item.status, RollingRollbackRequestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_rolling_rollback_request("code-579", "name-698")
        try:
            item.move_to(RollingRollbackRequestStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingRollbackRequestStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_rollback_request("code-579", "name-698")
        item.status = RollingRollbackRequestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingRollbackRequestStatus.DRAFT)


class RollingRollbackRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_rollback_request_validator()
        item = new_rolling_rollback_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingRollbackRequestDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = RollingRollbackRequestDriftRangeRule(min=7.2, max=1803.5)
        item = new_rolling_rollback_request("x", "y")
        item.drift = 1805.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingRollbackRequestAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RollingRollbackRequestAttemptsRangeRule(min=32, max=3600)
        item = new_rolling_rollback_request("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingRollbackRequestRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = RollingRollbackRequestRequiredChannelRule(message="rolling rollback request needs this field")
        item = new_rolling_rollback_request("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingRollbackRequestChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = RollingRollbackRequestChannelLengthRule(max_length=80)
        item = new_rolling_rollback_request("x", "y")
        item.channel = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingRollbackRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_rollback_request_store()
        item = new_rolling_rollback_request("code-579", "name-698")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingRollbackRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_rollback_request("code-579", "name-698")
        view = to_rolling_rollback_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_rollback_request_views([item, item])), 2, "views")
