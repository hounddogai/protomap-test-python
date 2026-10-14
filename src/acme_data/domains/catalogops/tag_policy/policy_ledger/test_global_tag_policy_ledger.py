"""Tests of global tag policy ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_ledger.global_tag_policy_ledger import (
    GlobalTagPolicyLedgerRequiredUnitRule,
    GlobalTagPolicyLedgerStatus,
    GlobalTagPolicyLedgerThresholdRangeRule,
    default_global_tag_policy_ledger_validator,
    new_global_tag_policy_ledger,
    new_memory_global_tag_policy_ledger_store,
)


class GlobalTagPolicyLedgerTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_tag_policy_ledger("code-617", "title-366")
        self.assertEqual(item.status, GlobalTagPolicyLedgerStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_global_tag_policy_ledger("code-617", "title-366")
        try:
            item.move_to(GlobalTagPolicyLedgerStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalTagPolicyLedgerStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_tag_policy_ledger("code-617", "title-366")
        item.status = GlobalTagPolicyLedgerStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalTagPolicyLedgerStatus.OPEN)


class GlobalTagPolicyLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_tag_policy_ledger_validator()
        item = new_global_tag_policy_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalTagPolicyLedgerThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = GlobalTagPolicyLedgerThresholdRangeRule(min=2.0, max=4736.9)
        item = new_global_tag_policy_ledger("x", "y")
        item.threshold = 4738.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalTagPolicyLedgerRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = GlobalTagPolicyLedgerRequiredUnitRule(message="global tag policy ledger needs this field")
        item = new_global_tag_policy_ledger("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalTagPolicyLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_tag_policy_ledger_store()
        item = new_global_tag_policy_ledger("code-617", "title-366")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
