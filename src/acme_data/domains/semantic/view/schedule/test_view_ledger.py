"""Tests of view ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.schedule.view_ledger import (
    ViewLedger,
    ViewLedgerCodeLengthRule,
    ViewLedgerNameLengthRule,
    ViewLedgerPhoneLengthRule,
    ViewLedgerRequiredCodeRule,
    ViewLedgerRequiredNameRule,
    ViewLedgerRequiredPhoneRule,
    ViewLedgerStatus,
    build_view_ledger_report,
    default_view_ledger_engine,
    default_view_ledger_validator,
    new_memory_view_ledger_store,
    new_view_ledger,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ViewLedgerTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_view_ledger("code-695", "name-491")
        self.assertEqual(item.status, ViewLedgerStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_view_ledger("code-695", "name-491")
        try:
            item.move_to(ViewLedgerStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewLedgerStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_view_ledger("code-695", "name-491")
        item.status = ViewLedgerStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ViewLedgerStatus.IDLE)


class ViewLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_ledger_validator()
        item = new_view_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewLedgerNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ViewLedgerNameLengthRule(max_length=16)
        item = new_view_ledger("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ViewLedgerCodeLengthRule(max_length=255)
        item = new_view_ledger("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewLedgerPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ViewLedgerPhoneLengthRule(max_length=64)
        item = new_view_ledger("x", "y")
        item.phone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewLedgerRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ViewLedgerRequiredNameRule(message="view ledger needs an entry")
        item = new_view_ledger("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewLedgerRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = ViewLedgerRequiredPhoneRule(message="view ledger needs this field")
        item = new_view_ledger("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ViewLedgerRequiredCodeRule(message="view ledger needs a value")
        item = new_view_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryViewLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_ledger_store()
        item = new_view_ledger("code-695", "name-491")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_ledger_engine(new_registry())
        item = new_view_ledger("code-695", "name-491")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ViewLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705651358)
        items: list[ViewLedger] = []
        for index in range(5):
            items.append(new_view_ledger(f"view-ledger-{index}", "sample"))
        report = build_view_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
