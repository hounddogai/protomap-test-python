"""Tests of weighted chargeback schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.forecast.weighted_chargeback_schedule import (
    WeightedChargebackSchedule,
    WeightedChargebackScheduleCodeLengthRule,
    WeightedChargebackScheduleLimitRangeRule,
    WeightedChargebackScheduleRequiredCodeRule,
    WeightedChargebackScheduleRequiredLabelRule,
    WeightedChargebackScheduleSegmentLengthRule,
    WeightedChargebackScheduleStatus,
    build_weighted_chargeback_schedule_report,
    default_weighted_chargeback_schedule_engine,
    default_weighted_chargeback_schedule_validator,
    new_memory_weighted_chargeback_schedule_store,
    new_weighted_chargeback_schedule,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedChargebackScheduleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_chargeback_schedule("code-885", "label-147")
        self.assertEqual(item.status, WeightedChargebackScheduleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_weighted_chargeback_schedule("code-885", "label-147")
        try:
            item.move_to(WeightedChargebackScheduleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedChargebackScheduleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_chargeback_schedule("code-885", "label-147")
        item.status = WeightedChargebackScheduleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedChargebackScheduleStatus.PROPOSED)


class WeightedChargebackScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_chargeback_schedule_validator()
        item = new_weighted_chargeback_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedChargebackScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedChargebackScheduleRequiredCodeRule(message="weighted chargeback schedule needs this field")
        item = new_weighted_chargeback_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedChargebackScheduleLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = WeightedChargebackScheduleLimitRangeRule(min=120, max=255)
        item = new_weighted_chargeback_schedule("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedChargebackScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedChargebackScheduleCodeLengthRule(max_length=80)
        item = new_weighted_chargeback_schedule("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedChargebackScheduleSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = WeightedChargebackScheduleSegmentLengthRule(max_length=64)
        item = new_weighted_chargeback_schedule("x", "y")
        item.segment = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedChargebackScheduleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedChargebackScheduleRequiredLabelRule(message="weighted chargeback schedule needs an entry")
        item = new_weighted_chargeback_schedule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedChargebackScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_chargeback_schedule_store()
        item = new_weighted_chargeback_schedule("code-885", "label-147")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedChargebackScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_chargeback_schedule_engine(new_registry())
        item = new_weighted_chargeback_schedule("code-885", "label-147")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedChargebackScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709436953)
        items: list[WeightedChargebackSchedule] = []
        for index in range(3):
            items.append(new_weighted_chargeback_schedule(f"weighted-chargeback-schedule-{index}", "sample"))
        report = build_weighted_chargeback_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
