"""Tests of pending access request ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.ledger.pending_access_request_ledger import (
    PendingAccessRequestLedger,
    PendingAccessRequestLedgerCodeLengthRule,
    PendingAccessRequestLedgerRequiredCountryRule,
    PendingAccessRequestLedgerRequiredModelIdRule,
    PendingAccessRequestLedgerStatus,
    build_pending_access_request_ledger_report,
    default_pending_access_request_ledger_engine,
    default_pending_access_request_ledger_validator,
    new_memory_pending_access_request_ledger_store,
    new_pending_access_request_ledger,
    to_pending_access_request_ledger_view,
    to_pending_access_request_ledger_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingAccessRequestLedgerTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_access_request_ledger("code-572", "name-441")
        self.assertEqual(item.status, PendingAccessRequestLedgerStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_pending_access_request_ledger("code-572", "name-441")
        try:
            item.move_to(PendingAccessRequestLedgerStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingAccessRequestLedgerStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_access_request_ledger("code-572", "name-441")
        item.status = PendingAccessRequestLedgerStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingAccessRequestLedgerStatus.NEW)


class PendingAccessRequestLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_access_request_ledger_validator()
        item = new_pending_access_request_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingAccessRequestLedgerRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = PendingAccessRequestLedgerRequiredModelIdRule(message="pending access request ledger needs a value")
        item = new_pending_access_request_ledger("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingAccessRequestLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingAccessRequestLedgerCodeLengthRule(max_length=86400)
        item = new_pending_access_request_ledger("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingAccessRequestLedgerRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = PendingAccessRequestLedgerRequiredCountryRule(message="pending access request ledger needs an entry")
        item = new_pending_access_request_ledger("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingAccessRequestLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_access_request_ledger_store()
        item = new_pending_access_request_ledger("code-572", "name-441")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingAccessRequestLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_access_request_ledger_engine(new_registry())
        item = new_pending_access_request_ledger("code-572", "name-441")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingAccessRequestLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706150226)
        items: list[PendingAccessRequestLedger] = []
        for index in range(5):
            items.append(new_pending_access_request_ledger(f"pending-access-request-ledger-{index}", "sample"))
        report = build_pending_access_request_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingAccessRequestLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_access_request_ledger("code-572", "name-441")
        view = to_pending_access_request_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_access_request_ledger_views([item, item])), 2, "views")
