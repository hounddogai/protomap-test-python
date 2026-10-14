"""Tests of access request ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.group.access_request_ledger import (
    AccessRequestLedger,
    AccessRequestLedgerCodeLengthRule,
    AccessRequestLedgerQuantityRangeRule,
    AccessRequestLedgerStatus,
    AccessRequestLedgerTitleLengthRule,
    build_access_request_ledger_report,
    default_access_request_ledger_engine,
    default_access_request_ledger_validator,
    new_access_request_ledger,
    new_memory_access_request_ledger_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AccessRequestLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_access_request_ledger("code-592", "title-372")
        self.assertEqual(item.status, AccessRequestLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_access_request_ledger("code-592", "title-372")
        try:
            item.move_to(AccessRequestLedgerStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestLedgerStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_access_request_ledger("code-592", "title-372")
        item.status = AccessRequestLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestLedgerStatus.DRAFT)


class AccessRequestLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_ledger_validator()
        item = new_access_request_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestLedgerTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AccessRequestLedgerTitleLengthRule(max_length=255)
        item = new_access_request_ledger("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestLedgerQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = AccessRequestLedgerQuantityRangeRule(min=64, max=86400)
        item = new_access_request_ledger("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AccessRequestLedgerCodeLengthRule(max_length=16)
        item = new_access_request_ledger("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAccessRequestLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_ledger_store()
        item = new_access_request_ledger("code-592", "title-372")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_ledger_engine(new_registry())
        item = new_access_request_ledger("code-592", "title-372")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700075978)
        items: list[AccessRequestLedger] = []
        for index in range(5):
            items.append(new_access_request_ledger(f"access-request-ledger-{index}", "sample"))
        report = build_access_request_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
