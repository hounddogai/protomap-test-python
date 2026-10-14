"""Tests of strict rule set draft."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_threshold.strict_rule_set_draft import (
    StrictRuleSetDraftStatus,
    default_strict_rule_set_draft_engine,
    new_memory_strict_rule_set_draft_store,
    new_strict_rule_set_draft,
)
from acme_data.kit.flags import new_registry


class StrictRuleSetDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_rule_set_draft("code-843", "name-360")
        self.assertEqual(item.status, StrictRuleSetDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_strict_rule_set_draft("code-843", "name-360")
        try:
            item.move_to(StrictRuleSetDraftStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictRuleSetDraftStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_rule_set_draft("code-843", "name-360")
        item.status = StrictRuleSetDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictRuleSetDraftStatus.OPEN)


class MemoryStrictRuleSetDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_rule_set_draft_store()
        item = new_strict_rule_set_draft("code-843", "name-360")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictRuleSetDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_rule_set_draft_engine(new_registry())
        item = new_strict_rule_set_draft("code-843", "name-360")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
