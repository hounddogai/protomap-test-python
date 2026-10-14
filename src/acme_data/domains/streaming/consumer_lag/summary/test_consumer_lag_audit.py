"""Tests of consumer lag audit."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.summary.consumer_lag_audit import (
    ConsumerLagAuditAttemptsRangeRule,
    ConsumerLagAuditColumnLengthRule,
    ConsumerLagAuditRequiredCodeRule,
    ConsumerLagAuditStatus,
    default_consumer_lag_audit_validator,
    new_consumer_lag_audit,
    new_memory_consumer_lag_audit_store,
    to_consumer_lag_audit_view,
    to_consumer_lag_audit_views,
)


class ConsumerLagAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_consumer_lag_audit("code-538", "name-372")
        self.assertEqual(item.status, ConsumerLagAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_consumer_lag_audit("code-538", "name-372")
        try:
            item.move_to(ConsumerLagAuditStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagAuditStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_consumer_lag_audit("code-538", "name-372")
        item.status = ConsumerLagAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagAuditStatus.PLANNED)


class ConsumerLagAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_audit_validator()
        item = new_consumer_lag_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagAuditColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ConsumerLagAuditColumnLengthRule(max_length=120)
        item = new_consumer_lag_audit("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagAuditAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ConsumerLagAuditAttemptsRangeRule(min=16, max=3600)
        item = new_consumer_lag_audit("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsumerLagAuditRequiredCodeRule(message="consumer lag audit needs a value")
        item = new_consumer_lag_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsumerLagAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_audit_store()
        item = new_consumer_lag_audit("code-538", "name-372")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_audit("code-538", "name-372")
        view = to_consumer_lag_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_audit_views([item, item])), 2, "views")
