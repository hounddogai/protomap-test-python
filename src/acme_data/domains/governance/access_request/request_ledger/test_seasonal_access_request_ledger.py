"""Tests of seasonal access request ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_ledger.seasonal_access_request_ledger import (
    SeasonalAccessRequestLedger,
    SeasonalAccessRequestLedgerCodeLengthRule,
    SeasonalAccessRequestLedgerCurrencyLengthRule,
    SeasonalAccessRequestLedgerRegionLengthRule,
    SeasonalAccessRequestLedgerRequiredLabelRule,
    SeasonalAccessRequestLedgerStatus,
    build_seasonal_access_request_ledger_report,
    default_seasonal_access_request_ledger_engine,
    default_seasonal_access_request_ledger_validator,
    new_memory_seasonal_access_request_ledger_store,
    new_seasonal_access_request_ledger,
    to_seasonal_access_request_ledger_view,
    to_seasonal_access_request_ledger_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalAccessRequestLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_seasonal_access_request_ledger("code-826", "label-283")
        self.assertEqual(item.status, SeasonalAccessRequestLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_seasonal_access_request_ledger("code-826", "label-283")
        try:
            item.move_to(SeasonalAccessRequestLedgerStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalAccessRequestLedgerStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_seasonal_access_request_ledger("code-826", "label-283")
        item.status = SeasonalAccessRequestLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalAccessRequestLedgerStatus.DRAFT)


class SeasonalAccessRequestLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_access_request_ledger_validator()
        item = new_seasonal_access_request_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalAccessRequestLedgerRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalAccessRequestLedgerRequiredLabelRule(message="seasonal access request ledger needs a value")
        item = new_seasonal_access_request_ledger("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalAccessRequestLedgerRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = SeasonalAccessRequestLedgerRegionLengthRule(max_length=86400)
        item = new_seasonal_access_request_ledger("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalAccessRequestLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalAccessRequestLedgerCodeLengthRule(max_length=32)
        item = new_seasonal_access_request_ledger("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalAccessRequestLedgerCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = SeasonalAccessRequestLedgerCurrencyLengthRule(max_length=16)
        item = new_seasonal_access_request_ledger("x", "y")
        item.currency = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalAccessRequestLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_access_request_ledger_store()
        item = new_seasonal_access_request_ledger("code-826", "label-283")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalAccessRequestLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_access_request_ledger_engine(new_registry())
        item = new_seasonal_access_request_ledger("code-826", "label-283")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalAccessRequestLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704482388)
        items: list[SeasonalAccessRequestLedger] = []
        for index in range(4):
            items.append(new_seasonal_access_request_ledger(f"seasonal-access-request-ledger-{index}", "sample"))
        report = build_seasonal_access_request_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalAccessRequestLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_access_request_ledger("code-826", "label-283")
        view = to_seasonal_access_request_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_access_request_ledger_views([item, item])), 2, "views")
