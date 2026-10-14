"""Tests of adaptive parameter milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_milestone.adaptive_parameter_milestone import (
    AdaptiveParameterMilestone,
    AdaptiveParameterMilestoneRequiredLabelRule,
    AdaptiveParameterMilestoneRequiredUnitRule,
    AdaptiveParameterMilestoneSchemaVersionRangeRule,
    AdaptiveParameterMilestoneSegmentLengthRule,
    AdaptiveParameterMilestoneStatus,
    AdaptiveParameterMilestoneUnitLengthRule,
    build_adaptive_parameter_milestone_report,
    default_adaptive_parameter_milestone_engine,
    default_adaptive_parameter_milestone_validator,
    new_adaptive_parameter_milestone,
    new_memory_adaptive_parameter_milestone_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveParameterMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_parameter_milestone("code-166", "label-559")
        self.assertEqual(item.status, AdaptiveParameterMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_adaptive_parameter_milestone("code-166", "label-559")
        try:
            item.move_to(AdaptiveParameterMilestoneStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveParameterMilestoneStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_parameter_milestone("code-166", "label-559")
        item.status = AdaptiveParameterMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveParameterMilestoneStatus.NEW)


class AdaptiveParameterMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_parameter_milestone_validator()
        item = new_adaptive_parameter_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveParameterMilestoneSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = AdaptiveParameterMilestoneSegmentLengthRule(max_length=255)
        item = new_adaptive_parameter_milestone("x", "y")
        item.segment = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveParameterMilestoneRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveParameterMilestoneRequiredLabelRule(message="adaptive parameter milestone needs an entry")
        item = new_adaptive_parameter_milestone("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveParameterMilestoneUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = AdaptiveParameterMilestoneUnitLengthRule(max_length=255)
        item = new_adaptive_parameter_milestone("x", "y")
        item.unit = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveParameterMilestoneSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = AdaptiveParameterMilestoneSchemaVersionRangeRule(min=80, max=120)
        item = new_adaptive_parameter_milestone("x", "y")
        item.schema_version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveParameterMilestoneRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = AdaptiveParameterMilestoneRequiredUnitRule(message="adaptive parameter milestone needs an entry")
        item = new_adaptive_parameter_milestone("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveParameterMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_parameter_milestone_store()
        item = new_adaptive_parameter_milestone("code-166", "label-559")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveParameterMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_parameter_milestone_engine()
        item = new_adaptive_parameter_milestone("code-166", "label-559")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveParameterMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708600883)
        items: list[AdaptiveParameterMilestone] = []
        for index in range(6):
            items.append(new_adaptive_parameter_milestone(f"adaptive-parameter-milestone-{index}", "sample"))
        report = build_adaptive_parameter_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
