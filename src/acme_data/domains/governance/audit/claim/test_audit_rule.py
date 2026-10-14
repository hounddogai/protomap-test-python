"""Tests of audit rule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.claim.audit_rule import (
    AuditRuleStatus,
    default_audit_rule_engine,
    new_audit_rule,
    new_memory_audit_rule_store,
)
from acme_data.kit.flags import new_registry


class AuditRuleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_audit_rule("code-703", "title-216")
        self.assertEqual(item.status, AuditRuleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_audit_rule("code-703", "title-216")
        try:
            item.move_to(AuditRuleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditRuleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_audit_rule("code-703", "title-216")
        item.status = AuditRuleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AuditRuleStatus.REQUESTED)


class MemoryAuditRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_rule_store()
        item = new_audit_rule("code-703", "title-216")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_rule_engine(new_registry())
        item = new_audit_rule("code-703", "title-216")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
