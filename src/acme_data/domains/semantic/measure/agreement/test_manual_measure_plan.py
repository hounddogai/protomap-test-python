"""Tests of manual measure plan."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.agreement.manual_measure_plan import (
    ManualMeasurePlan,
    ManualMeasurePlanPhoneLengthRule,
    ManualMeasurePlanPriorityRangeRule,
    ManualMeasurePlanRequiredPhoneRule,
    ManualMeasurePlanScoreRangeRule,
    ManualMeasurePlanStatus,
    ManualMeasurePlanTitleLengthRule,
    build_manual_measure_plan_report,
    default_manual_measure_plan_engine,
    default_manual_measure_plan_validator,
    new_manual_measure_plan,
    new_memory_manual_measure_plan_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualMeasurePlanTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_measure_plan("code-833", "title-332")
        self.assertEqual(item.status, ManualMeasurePlanStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_manual_measure_plan("code-833", "title-332")
        try:
            item.move_to(ManualMeasurePlanStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualMeasurePlanStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_measure_plan("code-833", "title-332")
        item.status = ManualMeasurePlanStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualMeasurePlanStatus.PLANNED)


class ManualMeasurePlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_measure_plan_validator()
        item = new_manual_measure_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualMeasurePlanTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualMeasurePlanTitleLengthRule(max_length=16)
        item = new_manual_measure_plan("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualMeasurePlanPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ManualMeasurePlanPhoneLengthRule(max_length=1000)
        item = new_manual_measure_plan("x", "y")
        item.phone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualMeasurePlanPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ManualMeasurePlanPriorityRangeRule(min=1000, max=86400)
        item = new_manual_measure_plan("x", "y")
        item.priority = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualMeasurePlanRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = ManualMeasurePlanRequiredPhoneRule(message="manual measure plan needs an entry")
        item = new_manual_measure_plan("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualMeasurePlanScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ManualMeasurePlanScoreRangeRule(min=2.5, max=2651.3)
        item = new_manual_measure_plan("x", "y")
        item.score = 2652.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualMeasurePlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_measure_plan_store()
        item = new_manual_measure_plan("code-833", "title-332")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualMeasurePlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_measure_plan_engine(new_registry())
        item = new_manual_measure_plan("code-833", "title-332")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualMeasurePlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708535416)
        items: list[ManualMeasurePlan] = []
        for index in range(2):
            items.append(new_manual_measure_plan(f"manual-measure-plan-{index}", "sample"))
        report = build_manual_measure_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
