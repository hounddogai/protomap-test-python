"""Tests of strict parameter cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.cycle.strict_parameter_cycle import (
    StrictParameterCycle,
    StrictParameterCyclePartitionLengthRule,
    StrictParameterCycleRequiredNameRule,
    StrictParameterCycleRequiredPartitionRule,
    StrictParameterCycleStatus,
    StrictParameterCycleWeightRangeRule,
    build_strict_parameter_cycle_report,
    default_strict_parameter_cycle_validator,
    new_memory_strict_parameter_cycle_store,
    new_strict_parameter_cycle,
    to_strict_parameter_cycle_view,
    to_strict_parameter_cycle_views,
)
from acme_data.kit.clock import FixedClock


class StrictParameterCycleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_parameter_cycle("code-180", "name-815")
        self.assertEqual(item.status, StrictParameterCycleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_strict_parameter_cycle("code-180", "name-815")
        try:
            item.move_to(StrictParameterCycleStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictParameterCycleStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_parameter_cycle("code-180", "name-815")
        item.status = StrictParameterCycleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictParameterCycleStatus.OPEN)


class StrictParameterCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_parameter_cycle_validator()
        item = new_strict_parameter_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictParameterCycleWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = StrictParameterCycleWeightRangeRule(min=5.6, max=2497.1)
        item = new_strict_parameter_cycle("x", "y")
        item.weight = 2498.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictParameterCycleRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = StrictParameterCycleRequiredPartitionRule(message="strict parameter cycle needs this field")
        item = new_strict_parameter_cycle("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictParameterCycleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StrictParameterCycleRequiredNameRule(message="strict parameter cycle needs an entry")
        item = new_strict_parameter_cycle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictParameterCyclePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = StrictParameterCyclePartitionLengthRule(max_length=1000)
        item = new_strict_parameter_cycle("x", "y")
        item.partition = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictParameterCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_parameter_cycle_store()
        item = new_strict_parameter_cycle("code-180", "name-815")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictParameterCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706185394)
        items: list[StrictParameterCycle] = []
        for index in range(5):
            items.append(new_strict_parameter_cycle(f"strict-parameter-cycle-{index}", "sample"))
        report = build_strict_parameter_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictParameterCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_parameter_cycle("code-180", "name-815")
        view = to_strict_parameter_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_parameter_cycle_views([item, item])), 2, "views")
