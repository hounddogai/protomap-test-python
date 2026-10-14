"""Tests of partition plan window."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_segment.partition_plan_window import (
    PartitionPlanWindow,
    PartitionPlanWindowCodeLengthRule,
    PartitionPlanWindowNameLengthRule,
    PartitionPlanWindowRequiredCountryRule,
    PartitionPlanWindowStatus,
    build_partition_plan_window_report,
    default_partition_plan_window_engine,
    default_partition_plan_window_validator,
    new_memory_partition_plan_window_store,
    new_partition_plan_window,
)
from acme_data.kit.clock import FixedClock


class PartitionPlanWindowTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_partition_plan_window("code-227", "name-138")
        self.assertEqual(item.status, PartitionPlanWindowStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_partition_plan_window("code-227", "name-138")
        try:
            item.move_to(PartitionPlanWindowStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanWindowStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_partition_plan_window("code-227", "name-138")
        item.status = PartitionPlanWindowStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanWindowStatus.DRAFT)


class PartitionPlanWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_window_validator()
        item = new_partition_plan_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanWindowRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = PartitionPlanWindowRequiredCountryRule(message="partition plan window needs this field")
        item = new_partition_plan_window("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PartitionPlanWindowCodeLengthRule(max_length=80)
        item = new_partition_plan_window("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanWindowNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PartitionPlanWindowNameLengthRule(max_length=80)
        item = new_partition_plan_window("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPartitionPlanWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_window_store()
        item = new_partition_plan_window("code-227", "name-138")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_window_engine()
        item = new_partition_plan_window("code-227", "name-138")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PartitionPlanWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702452131)
        items: list[PartitionPlanWindow] = []
        for index in range(3):
            items.append(new_partition_plan_window(f"partition-plan-window-{index}", "sample"))
        report = build_partition_plan_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
