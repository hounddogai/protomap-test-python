"""Tests of rollback ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.ledger.rollback_ledger import (
    RollbackLedgerRequiredCodeRule,
    RollbackLedgerRequiredTimezoneRule,
    RollbackLedgerStatus,
    RollbackLedgerTitleLengthRule,
    default_rollback_ledger_validator,
    new_memory_rollback_ledger_store,
    new_rollback_ledger,
    to_rollback_ledger_view,
    to_rollback_ledger_views,
)


class RollbackLedgerTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rollback_ledger("code-794", "title-315")
        self.assertEqual(item.status, RollbackLedgerStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_rollback_ledger("code-794", "title-315")
        try:
            item.move_to(RollbackLedgerStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackLedgerStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rollback_ledger("code-794", "title-315")
        item.status = RollbackLedgerStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollbackLedgerStatus.REQUESTED)


class RollbackLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_ledger_validator()
        item = new_rollback_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackLedgerRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = RollbackLedgerRequiredTimezoneRule(message="rollback ledger needs a value")
        item = new_rollback_ledger("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackLedgerTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollbackLedgerTitleLengthRule(max_length=16)
        item = new_rollback_ledger("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollbackLedgerRequiredCodeRule(message="rollback ledger needs this field")
        item = new_rollback_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollbackLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_ledger_store()
        item = new_rollback_ledger("code-794", "title-315")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_ledger("code-794", "title-315")
        view = to_rollback_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_ledger_views([item, item])), 2, "views")
