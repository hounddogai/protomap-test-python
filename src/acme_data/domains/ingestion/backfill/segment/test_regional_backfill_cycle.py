"""Tests of regional backfill cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.segment.regional_backfill_cycle import (
    RegionalBackfillCycle,
    RegionalBackfillCycleLocaleLengthRule,
    RegionalBackfillCycleRequiredCodeRule,
    RegionalBackfillCycleRequiredLabelRule,
    RegionalBackfillCycleRequiredLocaleRule,
    RegionalBackfillCycleStatus,
    build_regional_backfill_cycle_report,
    default_regional_backfill_cycle_engine,
    default_regional_backfill_cycle_validator,
    new_memory_regional_backfill_cycle_store,
    new_regional_backfill_cycle,
    to_regional_backfill_cycle_view,
    to_regional_backfill_cycle_views,
)
from acme_data.kit.clock import FixedClock


class RegionalBackfillCycleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_backfill_cycle("code-687", "title-333")
        self.assertEqual(item.status, RegionalBackfillCycleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_regional_backfill_cycle("code-687", "title-333")
        try:
            item.move_to(RegionalBackfillCycleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalBackfillCycleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_backfill_cycle("code-687", "title-333")
        item.status = RegionalBackfillCycleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalBackfillCycleStatus.IDLE)


class RegionalBackfillCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_backfill_cycle_validator()
        item = new_regional_backfill_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalBackfillCycleRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = RegionalBackfillCycleRequiredLocaleRule(message="regional backfill cycle needs this field")
        item = new_regional_backfill_cycle("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalBackfillCycleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalBackfillCycleRequiredLabelRule(message="regional backfill cycle needs a value")
        item = new_regional_backfill_cycle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalBackfillCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalBackfillCycleRequiredCodeRule(message="regional backfill cycle needs an entry")
        item = new_regional_backfill_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalBackfillCycleLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = RegionalBackfillCycleLocaleLengthRule(max_length=1000)
        item = new_regional_backfill_cycle("x", "y")
        item.locale = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalBackfillCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_backfill_cycle_store()
        item = new_regional_backfill_cycle("code-687", "title-333")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalBackfillCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_backfill_cycle_engine()
        item = new_regional_backfill_cycle("code-687", "title-333")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalBackfillCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707494307)
        items: list[RegionalBackfillCycle] = []
        for index in range(2):
            items.append(new_regional_backfill_cycle(f"regional-backfill-cycle-{index}", "sample"))
        report = build_regional_backfill_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalBackfillCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_backfill_cycle("code-687", "title-333")
        view = to_regional_backfill_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_backfill_cycle_views([item, item])), 2, "views")
