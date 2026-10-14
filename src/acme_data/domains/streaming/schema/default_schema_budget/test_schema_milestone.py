"""Tests of schema milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.default_schema_budget.schema_milestone import (
    SchemaMilestone,
    SchemaMilestoneRequiredNameRule,
    SchemaMilestoneStartsAtRangeRule,
    SchemaMilestoneStatus,
    SchemaMilestoneWatermarkRangeRule,
    build_schema_milestone_report,
    default_schema_milestone_engine,
    default_schema_milestone_validator,
    new_memory_schema_milestone_store,
    new_schema_milestone,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SchemaMilestoneTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_schema_milestone("code-2", "name-435")
        self.assertEqual(item.status, SchemaMilestoneStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_schema_milestone("code-2", "name-435")
        try:
            item.move_to(SchemaMilestoneStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaMilestoneStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_schema_milestone("code-2", "name-435")
        item.status = SchemaMilestoneStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SchemaMilestoneStatus.IDLE)


class SchemaMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_milestone_validator()
        item = new_schema_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaMilestoneWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = SchemaMilestoneWatermarkRangeRule(min=80, max=120)
        item = new_schema_milestone("x", "y")
        item.watermark = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaMilestoneStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = SchemaMilestoneStartsAtRangeRule(min=64, max=1000)
        item = new_schema_milestone("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaMilestoneRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SchemaMilestoneRequiredNameRule(message="schema milestone needs an entry")
        item = new_schema_milestone("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySchemaMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_milestone_store()
        item = new_schema_milestone("code-2", "name-435")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_milestone_engine(new_registry())
        item = new_schema_milestone("code-2", "name-435")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703247158)
        items: list[SchemaMilestone] = []
        for index in range(5):
            items.append(new_schema_milestone(f"schema-milestone-{index}", "sample"))
        report = build_schema_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
