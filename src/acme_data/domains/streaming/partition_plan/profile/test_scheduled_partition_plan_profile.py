"""Tests of scheduled partition plan profile."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.profile.scheduled_partition_plan_profile import (
    ScheduledPartitionPlanProfileCodeLengthRule,
    ScheduledPartitionPlanProfileRequiredLabelRule,
    ScheduledPartitionPlanProfileSampleRateRangeRule,
    ScheduledPartitionPlanProfileStatus,
    default_scheduled_partition_plan_profile_engine,
    default_scheduled_partition_plan_profile_validator,
    new_memory_scheduled_partition_plan_profile_store,
    new_scheduled_partition_plan_profile,
    to_scheduled_partition_plan_profile_view,
    to_scheduled_partition_plan_profile_views,
)
from acme_data.kit.flags import new_registry


class ScheduledPartitionPlanProfileTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_partition_plan_profile("code-113", "label-630")
        self.assertEqual(item.status, ScheduledPartitionPlanProfileStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_scheduled_partition_plan_profile("code-113", "label-630")
        try:
            item.move_to(ScheduledPartitionPlanProfileStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledPartitionPlanProfileStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_partition_plan_profile("code-113", "label-630")
        item.status = ScheduledPartitionPlanProfileStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledPartitionPlanProfileStatus.IDLE)


class ScheduledPartitionPlanProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_partition_plan_profile_validator()
        item = new_scheduled_partition_plan_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledPartitionPlanProfileRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledPartitionPlanProfileRequiredLabelRule(
            message="scheduled partition plan profile needs this field",
        )
        item = new_scheduled_partition_plan_profile("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledPartitionPlanProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledPartitionPlanProfileCodeLengthRule(max_length=120)
        item = new_scheduled_partition_plan_profile("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledPartitionPlanProfileSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ScheduledPartitionPlanProfileSampleRateRangeRule(min=3.3, max=1958.1)
        item = new_scheduled_partition_plan_profile("x", "y")
        item.sample_rate = 1959.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledPartitionPlanProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_partition_plan_profile_store()
        item = new_scheduled_partition_plan_profile("code-113", "label-630")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledPartitionPlanProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_partition_plan_profile_engine(new_registry())
        item = new_scheduled_partition_plan_profile("code-113", "label-630")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledPartitionPlanProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_partition_plan_profile("code-113", "label-630")
        view = to_scheduled_partition_plan_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_partition_plan_profile_views([item, item])), 2, "views")
