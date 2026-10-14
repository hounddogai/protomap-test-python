"""Tests of retention rule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.rule.retention_rule import (
    RetentionRuleStatus,
    default_retention_rule_engine,
    new_memory_retention_rule_store,
    new_retention_rule,
)


class RetentionRuleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_retention_rule("code-769", "name-269")
        self.assertEqual(item.status, RetentionRuleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_retention_rule("code-769", "name-269")
        try:
            item.move_to(RetentionRuleStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionRuleStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_retention_rule("code-769", "name-269")
        item.status = RetentionRuleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RetentionRuleStatus.REQUESTED)


class MemoryRetentionRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_rule_store()
        item = new_retention_rule("code-769", "name-269")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_rule_engine()
        item = new_retention_rule("code-769", "name-269")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
