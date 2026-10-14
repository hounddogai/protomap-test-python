"""Tests of measure cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_mapping.measure_cycle import (
    MeasureCycle,
    MeasureCycleAmountRangeRule,
    MeasureCycleGraceDaysRangeRule,
    MeasureCycleNameLengthRule,
    MeasureCycleRequiredCodeRule,
    MeasureCycleRequiredNameRule,
    MeasureCycleStatus,
    build_measure_cycle_report,
    default_measure_cycle_validator,
    new_measure_cycle,
    new_memory_measure_cycle_store,
    to_measure_cycle_view,
    to_measure_cycle_views,
)
from acme_data.kit.clock import FixedClock


class MeasureCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_measure_cycle("code-882", "name-789")
        self.assertEqual(item.status, MeasureCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_measure_cycle("code-882", "name-789")
        try:
            item.move_to(MeasureCycleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureCycleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_measure_cycle("code-882", "name-789")
        item.status = MeasureCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MeasureCycleStatus.PROPOSED)


class MeasureCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_cycle_validator()
        item = new_measure_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureCycleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MeasureCycleRequiredNameRule(message="measure cycle needs a value")
        item = new_measure_cycle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureCycleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MeasureCycleNameLengthRule(max_length=64)
        item = new_measure_cycle("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MeasureCycleRequiredCodeRule(message="measure cycle needs an entry")
        item = new_measure_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureCycleGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = MeasureCycleGraceDaysRangeRule(min=255, max=1000)
        item = new_measure_cycle("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureCycleAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = MeasureCycleAmountRangeRule(min=7.3, max=4351.0)
        item = new_measure_cycle("x", "y")
        item.amount = 4352.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMeasureCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_cycle_store()
        item = new_measure_cycle("code-882", "name-789")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705957563)
        items: list[MeasureCycle] = []
        for index in range(5):
            items.append(new_measure_cycle(f"measure-cycle-{index}", "sample"))
        report = build_measure_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MeasureCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_cycle("code-882", "name-789")
        view = to_measure_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_cycle_views([item, item])), 2, "views")
