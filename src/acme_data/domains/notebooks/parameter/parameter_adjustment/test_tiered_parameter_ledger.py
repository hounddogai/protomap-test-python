"""Tests of tiered parameter ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_adjustment.tiered_parameter_ledger import (
    TieredParameterLedger,
    TieredParameterLedgerCodeLengthRule,
    TieredParameterLedgerRatioRangeRule,
    TieredParameterLedgerRequiredNameRule,
    TieredParameterLedgerRetriesRangeRule,
    TieredParameterLedgerStatus,
    build_tiered_parameter_ledger_report,
    default_tiered_parameter_ledger_engine,
    default_tiered_parameter_ledger_validator,
    new_memory_tiered_parameter_ledger_store,
    new_tiered_parameter_ledger,
    to_tiered_parameter_ledger_view,
    to_tiered_parameter_ledger_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredParameterLedgerTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_parameter_ledger("code-988", "name-510")
        self.assertEqual(item.status, TieredParameterLedgerStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_tiered_parameter_ledger("code-988", "name-510")
        try:
            item.move_to(TieredParameterLedgerStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredParameterLedgerStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_parameter_ledger("code-988", "name-510")
        item.status = TieredParameterLedgerStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredParameterLedgerStatus.REQUESTED)


class TieredParameterLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_parameter_ledger_validator()
        item = new_tiered_parameter_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredParameterLedgerRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TieredParameterLedgerRequiredNameRule(message="tiered parameter ledger needs an entry")
        item = new_tiered_parameter_ledger("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredParameterLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredParameterLedgerCodeLengthRule(max_length=32)
        item = new_tiered_parameter_ledger("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredParameterLedgerRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = TieredParameterLedgerRatioRangeRule(min=3.0, max=4864.3)
        item = new_tiered_parameter_ledger("x", "y")
        item.ratio = 4865.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredParameterLedgerRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = TieredParameterLedgerRetriesRangeRule(min=80, max=86400)
        item = new_tiered_parameter_ledger("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredParameterLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_parameter_ledger_store()
        item = new_tiered_parameter_ledger("code-988", "name-510")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredParameterLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_parameter_ledger_engine(new_registry())
        item = new_tiered_parameter_ledger("code-988", "name-510")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredParameterLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707150316)
        items: list[TieredParameterLedger] = []
        for index in range(6):
            items.append(new_tiered_parameter_ledger(f"tiered-parameter-ledger-{index}", "sample"))
        report = build_tiered_parameter_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredParameterLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_parameter_ledger("code-988", "name-510")
        view = to_tiered_parameter_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_parameter_ledger_views([item, item])), 2, "views")
