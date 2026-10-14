"""Tests of rule set adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.adjustment.rule_set_adjustment import (
    RuleSetAdjustmentStatus,
    new_memory_rule_set_adjustment_store,
    new_rule_set_adjustment,
    to_rule_set_adjustment_view,
    to_rule_set_adjustment_views,
)


class RuleSetAdjustmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rule_set_adjustment("code-415", "title-517")
        self.assertEqual(item.status, RuleSetAdjustmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_rule_set_adjustment("code-415", "title-517")
        try:
            item.move_to(RuleSetAdjustmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetAdjustmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rule_set_adjustment("code-415", "title-517")
        item.status = RuleSetAdjustmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetAdjustmentStatus.CREATED)


class MemoryRuleSetAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_adjustment_store()
        item = new_rule_set_adjustment("code-415", "title-517")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_adjustment("code-415", "title-517")
        view = to_rule_set_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_adjustment_views([item, item])), 2, "views")
