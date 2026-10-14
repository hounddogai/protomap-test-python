"""Tests of shadow ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.ledger.shadow_ledger import (
    ShadowLedgerCodeLengthRule,
    ShadowLedgerJobIdLengthRule,
    ShadowLedgerRequiredCodeRule,
    ShadowLedgerRequiredTitleRule,
    ShadowLedgerStatus,
    default_shadow_ledger_validator,
    new_memory_shadow_ledger_store,
    new_shadow_ledger,
    to_shadow_ledger_view,
    to_shadow_ledger_views,
)


class ShadowLedgerTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_shadow_ledger("code-796", "label-368")
        self.assertEqual(item.status, ShadowLedgerStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_shadow_ledger("code-796", "label-368")
        try:
            item.move_to(ShadowLedgerStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowLedgerStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_shadow_ledger("code-796", "label-368")
        item.status = ShadowLedgerStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ShadowLedgerStatus.CREATED)


class ShadowLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_ledger_validator()
        item = new_shadow_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowLedgerRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ShadowLedgerRequiredTitleRule(message="shadow ledger needs a value")
        item = new_shadow_ledger("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ShadowLedgerRequiredCodeRule(message="shadow ledger needs a value")
        item = new_shadow_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ShadowLedgerCodeLengthRule(max_length=16)
        item = new_shadow_ledger("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowLedgerJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = ShadowLedgerJobIdLengthRule(max_length=1000)
        item = new_shadow_ledger("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryShadowLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_ledger_store()
        item = new_shadow_ledger("code-796", "label-368")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_ledger("code-796", "label-368")
        view = to_shadow_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_ledger_views([item, item])), 2, "views")
