"""Tests of manual masking rule window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_proposal.manual_masking_rule_window import (
    ManualMaskingRuleWindowStatus,
    new_manual_masking_rule_window,
    new_memory_manual_masking_rule_window_store,
)


class ManualMaskingRuleWindowTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_masking_rule_window("code-153", "name-871")
        self.assertEqual(item.status, ManualMaskingRuleWindowStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_manual_masking_rule_window("code-153", "name-871")
        try:
            item.move_to(ManualMaskingRuleWindowStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualMaskingRuleWindowStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_masking_rule_window("code-153", "name-871")
        item.status = ManualMaskingRuleWindowStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualMaskingRuleWindowStatus.DRAFT)


class MemoryManualMaskingRuleWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_masking_rule_window_store()
        item = new_manual_masking_rule_window("code-153", "name-871")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
