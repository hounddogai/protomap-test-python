"""Tests of tiered rule set schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_baseline.tiered_rule_set_schedule import (
    TieredRuleSetScheduleStatus,
    new_memory_tiered_rule_set_schedule_store,
    new_tiered_rule_set_schedule,
)


class TieredRuleSetScheduleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_rule_set_schedule("code-72", "title-203")
        self.assertEqual(item.status, TieredRuleSetScheduleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_tiered_rule_set_schedule("code-72", "title-203")
        try:
            item.move_to(TieredRuleSetScheduleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredRuleSetScheduleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_rule_set_schedule("code-72", "title-203")
        item.status = TieredRuleSetScheduleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredRuleSetScheduleStatus.DRAFT)


class MemoryTieredRuleSetScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_rule_set_schedule_store()
        item = new_tiered_rule_set_schedule("code-72", "title-203")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
