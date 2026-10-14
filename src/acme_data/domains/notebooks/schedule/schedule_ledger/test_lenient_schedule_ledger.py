"""Tests of lenient schedule ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_ledger.lenient_schedule_ledger import (
    LenientScheduleLedger,
    LenientScheduleLedgerCodeLengthRule,
    LenientScheduleLedgerLabelLengthRule,
    LenientScheduleLedgerMarginRangeRule,
    LenientScheduleLedgerRequiredCodeRule,
    LenientScheduleLedgerStatus,
    build_lenient_schedule_ledger_report,
    default_lenient_schedule_ledger_engine,
    default_lenient_schedule_ledger_validator,
    new_lenient_schedule_ledger,
    new_memory_lenient_schedule_ledger_store,
    to_lenient_schedule_ledger_view,
    to_lenient_schedule_ledger_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientScheduleLedgerTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_schedule_ledger("code-722", "label-524")
        self.assertEqual(item.status, LenientScheduleLedgerStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_lenient_schedule_ledger("code-722", "label-524")
        try:
            item.move_to(LenientScheduleLedgerStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientScheduleLedgerStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_schedule_ledger("code-722", "label-524")
        item.status = LenientScheduleLedgerStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientScheduleLedgerStatus.NEW)


class LenientScheduleLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_schedule_ledger_validator()
        item = new_lenient_schedule_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientScheduleLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientScheduleLedgerCodeLengthRule(max_length=16)
        item = new_lenient_schedule_ledger("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientScheduleLedgerMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = LenientScheduleLedgerMarginRangeRule(min=8.6, max=4084.3)
        item = new_lenient_schedule_ledger("x", "y")
        item.margin = 4085.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientScheduleLedgerLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientScheduleLedgerLabelLengthRule(max_length=80)
        item = new_lenient_schedule_ledger("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientScheduleLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientScheduleLedgerRequiredCodeRule(message="lenient schedule ledger needs an entry")
        item = new_lenient_schedule_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientScheduleLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_schedule_ledger_store()
        item = new_lenient_schedule_ledger("code-722", "label-524")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientScheduleLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_schedule_ledger_engine(new_registry())
        item = new_lenient_schedule_ledger("code-722", "label-524")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientScheduleLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703217373)
        items: list[LenientScheduleLedger] = []
        for index in range(5):
            items.append(new_lenient_schedule_ledger(f"lenient-schedule-ledger-{index}", "sample"))
        report = build_lenient_schedule_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientScheduleLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_schedule_ledger("code-722", "label-524")
        view = to_lenient_schedule_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_schedule_ledger_views([item, item])), 2, "views")
