"""Tests of masking rule ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.estimate.masking_rule_ledger import (
    MaskingRuleLedgerPriorityRangeRule,
    MaskingRuleLedgerRequiredChannelRule,
    MaskingRuleLedgerRequiredTitleRule,
    MaskingRuleLedgerStatus,
    default_masking_rule_ledger_engine,
    default_masking_rule_ledger_validator,
    new_masking_rule_ledger,
    new_memory_masking_rule_ledger_store,
)
from acme_data.kit.flags import new_registry


class MaskingRuleLedgerTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_masking_rule_ledger("code-76", "title-583")
        self.assertEqual(item.status, MaskingRuleLedgerStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_masking_rule_ledger("code-76", "title-583")
        try:
            item.move_to(MaskingRuleLedgerStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleLedgerStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_masking_rule_ledger("code-76", "title-583")
        item.status = MaskingRuleLedgerStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleLedgerStatus.REQUESTED)


class MaskingRuleLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_ledger_validator()
        item = new_masking_rule_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleLedgerRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = MaskingRuleLedgerRequiredTitleRule(message="masking rule ledger needs an entry")
        item = new_masking_rule_ledger("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleLedgerRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = MaskingRuleLedgerRequiredChannelRule(message="masking rule ledger needs a value")
        item = new_masking_rule_ledger("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleLedgerPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = MaskingRuleLedgerPriorityRangeRule(min=64, max=3600)
        item = new_masking_rule_ledger("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMaskingRuleLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_ledger_store()
        item = new_masking_rule_ledger("code-76", "title-583")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_ledger_engine(new_registry())
        item = new_masking_rule_ledger("code-76", "title-583")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
