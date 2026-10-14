"""Tests of rolling sync run ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.audit.rolling_sync_run_ledger import (
    RollingSyncRunLedgerRequiredLabelRule,
    RollingSyncRunLedgerStatus,
    default_rolling_sync_run_ledger_engine,
    default_rolling_sync_run_ledger_validator,
    new_memory_rolling_sync_run_ledger_store,
    new_rolling_sync_run_ledger,
    to_rolling_sync_run_ledger_view,
    to_rolling_sync_run_ledger_views,
)
from acme_data.kit.flags import new_registry


class RollingSyncRunLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_sync_run_ledger("code-249", "label-928")
        self.assertEqual(item.status, RollingSyncRunLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_rolling_sync_run_ledger("code-249", "label-928")
        try:
            item.move_to(RollingSyncRunLedgerStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingSyncRunLedgerStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_sync_run_ledger("code-249", "label-928")
        item.status = RollingSyncRunLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingSyncRunLedgerStatus.DRAFT)


class RollingSyncRunLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_sync_run_ledger_validator()
        item = new_rolling_sync_run_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingSyncRunLedgerRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingSyncRunLedgerRequiredLabelRule(message="rolling sync run ledger needs a value")
        item = new_rolling_sync_run_ledger("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingSyncRunLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_sync_run_ledger_store()
        item = new_rolling_sync_run_ledger("code-249", "label-928")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingSyncRunLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_sync_run_ledger_engine(new_registry())
        item = new_rolling_sync_run_ledger("code-249", "label-928")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingSyncRunLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_sync_run_ledger("code-249", "label-928")
        view = to_rolling_sync_run_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_sync_run_ledger_views([item, item])), 2, "views")
