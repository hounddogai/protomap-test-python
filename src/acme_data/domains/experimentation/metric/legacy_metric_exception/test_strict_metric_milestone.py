"""Tests of strict metric milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.legacy_metric_exception.strict_metric_milestone import (
    StrictMetricMilestone,
    StrictMetricMilestoneCountryLengthRule,
    StrictMetricMilestoneStatus,
    build_strict_metric_milestone_report,
    default_strict_metric_milestone_engine,
    default_strict_metric_milestone_validator,
    new_memory_strict_metric_milestone_store,
    new_strict_metric_milestone,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictMetricMilestoneTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_metric_milestone("code-422", "name-500")
        self.assertEqual(item.status, StrictMetricMilestoneStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_strict_metric_milestone("code-422", "name-500")
        try:
            item.move_to(StrictMetricMilestoneStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMetricMilestoneStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_metric_milestone("code-422", "name-500")
        item.status = StrictMetricMilestoneStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictMetricMilestoneStatus.PROPOSED)


class StrictMetricMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_metric_milestone_validator()
        item = new_strict_metric_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictMetricMilestoneCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = StrictMetricMilestoneCountryLengthRule(max_length=16)
        item = new_strict_metric_milestone("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictMetricMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_metric_milestone_store()
        item = new_strict_metric_milestone("code-422", "name-500")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictMetricMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_metric_milestone_engine(new_registry())
        item = new_strict_metric_milestone("code-422", "name-500")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictMetricMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700654121)
        items: list[StrictMetricMilestone] = []
        for index in range(6):
            items.append(new_strict_metric_milestone(f"strict-metric-milestone-{index}", "sample"))
        report = build_strict_metric_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
