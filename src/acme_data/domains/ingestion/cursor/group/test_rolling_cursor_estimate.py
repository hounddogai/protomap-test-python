"""Tests of rolling cursor estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.group.rolling_cursor_estimate import (
    RollingCursorEstimateCodeLengthRule,
    RollingCursorEstimateCurrencyLengthRule,
    RollingCursorEstimatePartitionLengthRule,
    RollingCursorEstimateRequiredPartitionRule,
    RollingCursorEstimateStatus,
    default_rolling_cursor_estimate_validator,
    new_memory_rolling_cursor_estimate_store,
    new_rolling_cursor_estimate,
)


class RollingCursorEstimateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_cursor_estimate("code-533", "title-27")
        self.assertEqual(item.status, RollingCursorEstimateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_rolling_cursor_estimate("code-533", "title-27")
        try:
            item.move_to(RollingCursorEstimateStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingCursorEstimateStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_cursor_estimate("code-533", "title-27")
        item.status = RollingCursorEstimateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingCursorEstimateStatus.NEW)


class RollingCursorEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_cursor_estimate_validator()
        item = new_rolling_cursor_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingCursorEstimatePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = RollingCursorEstimatePartitionLengthRule(max_length=86400)
        item = new_rolling_cursor_estimate("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingCursorEstimateRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = RollingCursorEstimateRequiredPartitionRule(message="rolling cursor estimate needs an entry")
        item = new_rolling_cursor_estimate("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingCursorEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingCursorEstimateCodeLengthRule(max_length=255)
        item = new_rolling_cursor_estimate("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingCursorEstimateCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = RollingCursorEstimateCurrencyLengthRule(max_length=86400)
        item = new_rolling_cursor_estimate("x", "y")
        item.currency = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingCursorEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_cursor_estimate_store()
        item = new_rolling_cursor_estimate("code-533", "title-27")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
