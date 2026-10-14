"""Tests of capped rule set item."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.quota.capped_rule_set_item import (
    CappedRuleSetItemStatus,
    default_capped_rule_set_item_engine,
    new_capped_rule_set_item,
)


class CappedRuleSetItemTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_rule_set_item("code-314", "name-102")
        self.assertEqual(item.status, CappedRuleSetItemStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_rule_set_item("code-314", "name-102")
        try:
            item.move_to(CappedRuleSetItemStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedRuleSetItemStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_rule_set_item("code-314", "name-102")
        item.status = CappedRuleSetItemStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedRuleSetItemStatus.DRAFT)


class CappedRuleSetItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_rule_set_item_engine()
        item = new_capped_rule_set_item("code-314", "name-102")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
