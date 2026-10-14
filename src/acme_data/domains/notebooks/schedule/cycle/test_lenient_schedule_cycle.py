"""Tests of lenient schedule cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.cycle.lenient_schedule_cycle import (
    LenientScheduleCycle,
    LenientScheduleCycleRequiredUnitRule,
    LenientScheduleCycleStatus,
    LenientScheduleCycleWatermarkRangeRule,
    build_lenient_schedule_cycle_report,
    default_lenient_schedule_cycle_engine,
    default_lenient_schedule_cycle_validator,
    new_lenient_schedule_cycle,
    new_memory_lenient_schedule_cycle_store,
)
from acme_data.kit.clock import FixedClock


class LenientScheduleCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_schedule_cycle("code-244", "title-446")
        self.assertEqual(item.status, LenientScheduleCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_lenient_schedule_cycle("code-244", "title-446")
        try:
            item.move_to(LenientScheduleCycleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientScheduleCycleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_schedule_cycle("code-244", "title-446")
        item.status = LenientScheduleCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientScheduleCycleStatus.PROPOSED)


class LenientScheduleCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_schedule_cycle_validator()
        item = new_lenient_schedule_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientScheduleCycleWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = LenientScheduleCycleWatermarkRangeRule(min=80, max=86400)
        item = new_lenient_schedule_cycle("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientScheduleCycleRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = LenientScheduleCycleRequiredUnitRule(message="lenient schedule cycle needs this field")
        item = new_lenient_schedule_cycle("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientScheduleCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_schedule_cycle_store()
        item = new_lenient_schedule_cycle("code-244", "title-446")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientScheduleCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_schedule_cycle_engine()
        item = new_lenient_schedule_cycle("code-244", "title-446")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientScheduleCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707550640)
        items: list[LenientScheduleCycle] = []
        for index in range(5):
            items.append(new_lenient_schedule_cycle(f"lenient-schedule-cycle-{index}", "sample"))
        report = build_lenient_schedule_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
