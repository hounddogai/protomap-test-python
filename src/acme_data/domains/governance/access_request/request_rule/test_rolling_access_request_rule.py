"""Tests of rolling access request rule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_rule.rolling_access_request_rule import (
    RollingAccessRequestRuleStatus,
    default_rolling_access_request_rule_engine,
    new_memory_rolling_access_request_rule_store,
    new_rolling_access_request_rule,
)
from acme_data.kit.flags import new_registry


class RollingAccessRequestRuleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_access_request_rule("code-223", "label-549")
        self.assertEqual(item.status, RollingAccessRequestRuleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_rolling_access_request_rule("code-223", "label-549")
        try:
            item.move_to(RollingAccessRequestRuleStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingAccessRequestRuleStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_access_request_rule("code-223", "label-549")
        item.status = RollingAccessRequestRuleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingAccessRequestRuleStatus.PLANNED)


class MemoryRollingAccessRequestRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_access_request_rule_store()
        item = new_rolling_access_request_rule("code-223", "label-549")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingAccessRequestRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_access_request_rule_engine(new_registry())
        item = new_rolling_access_request_rule("code-223", "label-549")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
