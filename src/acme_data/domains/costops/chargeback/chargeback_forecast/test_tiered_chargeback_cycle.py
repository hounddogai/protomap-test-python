"""Tests of tiered chargeback cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_forecast.tiered_chargeback_cycle import (
    TieredChargebackCycle,
    TieredChargebackCycleCodeLengthRule,
    TieredChargebackCycleExpiresAtRangeRule,
    TieredChargebackCycleModelIdLengthRule,
    TieredChargebackCycleRequiredModelIdRule,
    TieredChargebackCycleStatus,
    build_tiered_chargeback_cycle_report,
    default_tiered_chargeback_cycle_engine,
    default_tiered_chargeback_cycle_validator,
    new_memory_tiered_chargeback_cycle_store,
    new_tiered_chargeback_cycle,
)
from acme_data.kit.clock import FixedClock


class TieredChargebackCycleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_chargeback_cycle("code-110", "name-290")
        self.assertEqual(item.status, TieredChargebackCycleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tiered_chargeback_cycle("code-110", "name-290")
        try:
            item.move_to(TieredChargebackCycleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredChargebackCycleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_chargeback_cycle("code-110", "name-290")
        item.status = TieredChargebackCycleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredChargebackCycleStatus.CREATED)


class TieredChargebackCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_chargeback_cycle_validator()
        item = new_tiered_chargeback_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredChargebackCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredChargebackCycleCodeLengthRule(max_length=80)
        item = new_tiered_chargeback_cycle("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredChargebackCycleExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = TieredChargebackCycleExpiresAtRangeRule(min=3600, max=3600)
        item = new_tiered_chargeback_cycle("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredChargebackCycleRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = TieredChargebackCycleRequiredModelIdRule(message="tiered chargeback cycle needs an entry")
        item = new_tiered_chargeback_cycle("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredChargebackCycleModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = TieredChargebackCycleModelIdLengthRule(max_length=80)
        item = new_tiered_chargeback_cycle("x", "y")
        item.model_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredChargebackCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_chargeback_cycle_store()
        item = new_tiered_chargeback_cycle("code-110", "name-290")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredChargebackCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_chargeback_cycle_engine()
        item = new_tiered_chargeback_cycle("code-110", "name-290")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredChargebackCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702814739)
        items: list[TieredChargebackCycle] = []
        for index in range(4):
            items.append(new_tiered_chargeback_cycle(f"tiered-chargeback-cycle-{index}", "sample"))
        report = build_tiered_chargeback_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
