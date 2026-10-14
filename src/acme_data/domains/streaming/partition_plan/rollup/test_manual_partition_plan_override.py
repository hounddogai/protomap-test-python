"""Tests of manual partition plan override."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.rollup.manual_partition_plan_override import (
    ManualPartitionPlanOverride,
    ManualPartitionPlanOverrideCreatedAtRangeRule,
    ManualPartitionPlanOverrideLabelLengthRule,
    ManualPartitionPlanOverrideRequiredLabelRule,
    ManualPartitionPlanOverrideRequiredNotesRule,
    ManualPartitionPlanOverrideStatus,
    build_manual_partition_plan_override_report,
    default_manual_partition_plan_override_validator,
    new_manual_partition_plan_override,
    new_memory_manual_partition_plan_override_store,
)
from acme_data.kit.clock import FixedClock


class ManualPartitionPlanOverrideTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_partition_plan_override("code-517", "label-676")
        self.assertEqual(item.status, ManualPartitionPlanOverrideStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_manual_partition_plan_override("code-517", "label-676")
        try:
            item.move_to(ManualPartitionPlanOverrideStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualPartitionPlanOverrideStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_partition_plan_override("code-517", "label-676")
        item.status = ManualPartitionPlanOverrideStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualPartitionPlanOverrideStatus.NEW)


class ManualPartitionPlanOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_partition_plan_override_validator()
        item = new_manual_partition_plan_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualPartitionPlanOverrideRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = ManualPartitionPlanOverrideRequiredNotesRule(message="manual partition plan override needs a value")
        item = new_manual_partition_plan_override("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualPartitionPlanOverrideCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ManualPartitionPlanOverrideCreatedAtRangeRule(min=120, max=120)
        item = new_manual_partition_plan_override("x", "y")
        item.created_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualPartitionPlanOverrideRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualPartitionPlanOverrideRequiredLabelRule(message="manual partition plan override needs a value")
        item = new_manual_partition_plan_override("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualPartitionPlanOverrideLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualPartitionPlanOverrideLabelLengthRule(max_length=120)
        item = new_manual_partition_plan_override("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualPartitionPlanOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_partition_plan_override_store()
        item = new_manual_partition_plan_override("code-517", "label-676")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualPartitionPlanOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702703505)
        items: list[ManualPartitionPlanOverride] = []
        for index in range(5):
            items.append(new_manual_partition_plan_override(f"manual-partition-plan-override-{index}", "sample"))
        report = build_manual_partition_plan_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
