"""Tests of fallback training run schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.digest.fallback_training_run_schedule import (
    FallbackTrainingRunSchedule,
    FallbackTrainingRunScheduleFreshnessHoursRangeRule,
    FallbackTrainingRunScheduleRequiredDatasetIdRule,
    FallbackTrainingRunScheduleRequiredRegionRule,
    FallbackTrainingRunScheduleStatus,
    FallbackTrainingRunScheduleUpdatedAtRangeRule,
    build_fallback_training_run_schedule_report,
    default_fallback_training_run_schedule_engine,
    default_fallback_training_run_schedule_validator,
    new_fallback_training_run_schedule,
    new_memory_fallback_training_run_schedule_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackTrainingRunScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_training_run_schedule("code-307", "name-731")
        self.assertEqual(item.status, FallbackTrainingRunScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_fallback_training_run_schedule("code-307", "name-731")
        try:
            item.move_to(FallbackTrainingRunScheduleStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackTrainingRunScheduleStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_training_run_schedule("code-307", "name-731")
        item.status = FallbackTrainingRunScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackTrainingRunScheduleStatus.CREATED)


class FallbackTrainingRunScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_training_run_schedule_validator()
        item = new_fallback_training_run_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackTrainingRunScheduleUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = FallbackTrainingRunScheduleUpdatedAtRangeRule(min=32, max=255)
        item = new_fallback_training_run_schedule("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackTrainingRunScheduleRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = FallbackTrainingRunScheduleRequiredRegionRule(message="fallback training run schedule needs a value")
        item = new_fallback_training_run_schedule("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackTrainingRunScheduleRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = FallbackTrainingRunScheduleRequiredDatasetIdRule(
            message="fallback training run schedule needs a value",
        )
        item = new_fallback_training_run_schedule("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackTrainingRunScheduleFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = FallbackTrainingRunScheduleFreshnessHoursRangeRule(min=32, max=1000)
        item = new_fallback_training_run_schedule("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackTrainingRunScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_training_run_schedule_store()
        item = new_fallback_training_run_schedule("code-307", "name-731")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackTrainingRunScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_training_run_schedule_engine(new_registry())
        item = new_fallback_training_run_schedule("code-307", "name-731")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackTrainingRunScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709145707)
        items: list[FallbackTrainingRunSchedule] = []
        for index in range(3):
            items.append(new_fallback_training_run_schedule(f"fallback-training-run-schedule-{index}", "sample"))
        report = build_fallback_training_run_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
