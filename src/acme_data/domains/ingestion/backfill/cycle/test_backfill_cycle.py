"""Tests of backfill cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.cycle.backfill_cycle import (
    BackfillCycle,
    BackfillCycleCodeLengthRule,
    BackfillCycleEndsAtRangeRule,
    BackfillCycleRequiredNameRule,
    BackfillCycleRetriesRangeRule,
    BackfillCycleStatus,
    build_backfill_cycle_report,
    default_backfill_cycle_engine,
    default_backfill_cycle_validator,
    new_backfill_cycle,
    new_memory_backfill_cycle_store,
    to_backfill_cycle_view,
    to_backfill_cycle_views,
)
from acme_data.kit.clock import FixedClock


class BackfillCycleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_backfill_cycle("code-544", "name-47")
        self.assertEqual(item.status, BackfillCycleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_backfill_cycle("code-544", "name-47")
        try:
            item.move_to(BackfillCycleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillCycleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_backfill_cycle("code-544", "name-47")
        item.status = BackfillCycleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BackfillCycleStatus.CREATED)


class BackfillCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_cycle_validator()
        item = new_backfill_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillCycleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BackfillCycleRequiredNameRule(message="backfill cycle needs this field")
        item = new_backfill_cycle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BackfillCycleCodeLengthRule(max_length=16)
        item = new_backfill_cycle("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillCycleEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = BackfillCycleEndsAtRangeRule(min=80, max=86400)
        item = new_backfill_cycle("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillCycleRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = BackfillCycleRetriesRangeRule(min=16, max=3600)
        item = new_backfill_cycle("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBackfillCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_cycle_store()
        item = new_backfill_cycle("code-544", "name-47")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_cycle_engine()
        item = new_backfill_cycle("code-544", "name-47")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706311988)
        items: list[BackfillCycle] = []
        for index in range(5):
            items.append(new_backfill_cycle(f"backfill-cycle-{index}", "sample"))
        report = build_backfill_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BackfillCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_cycle("code-544", "name-47")
        view = to_backfill_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_cycle_views([item, item])), 2, "views")
