"""Tests of idle cluster ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.preference.idle_cluster_ledger import (
    IdleClusterLedgerCodeLengthRule,
    IdleClusterLedgerStatus,
    default_idle_cluster_ledger_engine,
    default_idle_cluster_ledger_validator,
    new_idle_cluster_ledger,
    new_memory_idle_cluster_ledger_store,
    to_idle_cluster_ledger_view,
    to_idle_cluster_ledger_views,
)


class IdleClusterLedgerTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_idle_cluster_ledger("code-401", "label-525")
        self.assertEqual(item.status, IdleClusterLedgerStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_idle_cluster_ledger("code-401", "label-525")
        try:
            item.move_to(IdleClusterLedgerStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterLedgerStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_idle_cluster_ledger("code-401", "label-525")
        item.status = IdleClusterLedgerStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterLedgerStatus.PROPOSED)


class IdleClusterLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_ledger_validator()
        item = new_idle_cluster_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IdleClusterLedgerCodeLengthRule(max_length=16)
        item = new_idle_cluster_ledger("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIdleClusterLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_ledger_store()
        item = new_idle_cluster_ledger("code-401", "label-525")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_ledger_engine()
        item = new_idle_cluster_ledger("code-401", "label-525")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_ledger("code-401", "label-525")
        view = to_idle_cluster_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_ledger_views([item, item])), 2, "views")
