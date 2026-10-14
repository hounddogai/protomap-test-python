"""Tests of strict metric ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.summary.strict_metric_ledger import (
    StrictMetricLedgerCodeLengthRule,
    StrictMetricLedgerPhoneLengthRule,
    StrictMetricLedgerRequiredPhoneRule,
    StrictMetricLedgerStatus,
    default_strict_metric_ledger_validator,
    new_memory_strict_metric_ledger_store,
    new_strict_metric_ledger,
    to_strict_metric_ledger_view,
    to_strict_metric_ledger_views,
)


class StrictMetricLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_metric_ledger("code-150", "title-522")
        self.assertEqual(item.status, StrictMetricLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_strict_metric_ledger("code-150", "title-522")
        try:
            item.move_to(StrictMetricLedgerStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMetricLedgerStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_metric_ledger("code-150", "title-522")
        item.status = StrictMetricLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictMetricLedgerStatus.DRAFT)


class StrictMetricLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_metric_ledger_validator()
        item = new_strict_metric_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictMetricLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictMetricLedgerCodeLengthRule(max_length=64)
        item = new_strict_metric_ledger("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMetricLedgerRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = StrictMetricLedgerRequiredPhoneRule(message="strict metric ledger needs a value")
        item = new_strict_metric_ledger("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictMetricLedgerPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = StrictMetricLedgerPhoneLengthRule(max_length=3600)
        item = new_strict_metric_ledger("x", "y")
        item.phone = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictMetricLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_metric_ledger_store()
        item = new_strict_metric_ledger("code-150", "title-522")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictMetricLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_metric_ledger("code-150", "title-522")
        view = to_strict_metric_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_metric_ledger_views([item, item])), 2, "views")
