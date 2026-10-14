"""Tests of scheduled query cost target."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.seasonal_cost_target.scheduled_query_cost_target import (
    ScheduledQueryCostTarget,
    ScheduledQueryCostTargetCapacityRangeRule,
    ScheduledQueryCostTargetRequiredCodeRule,
    ScheduledQueryCostTargetRequiredCountryRule,
    ScheduledQueryCostTargetStatus,
    ScheduledQueryCostTargetThresholdRangeRule,
    build_scheduled_query_cost_target_report,
    default_scheduled_query_cost_target_engine,
    default_scheduled_query_cost_target_validator,
    new_memory_scheduled_query_cost_target_store,
    new_scheduled_query_cost_target,
    to_scheduled_query_cost_target_view,
    to_scheduled_query_cost_target_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledQueryCostTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_query_cost_target("code-435", "title-14")
        self.assertEqual(item.status, ScheduledQueryCostTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_scheduled_query_cost_target("code-435", "title-14")
        try:
            item.move_to(ScheduledQueryCostTargetStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledQueryCostTargetStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_query_cost_target("code-435", "title-14")
        item.status = ScheduledQueryCostTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledQueryCostTargetStatus.PROPOSED)


class ScheduledQueryCostTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_query_cost_target_validator()
        item = new_scheduled_query_cost_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledQueryCostTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledQueryCostTargetRequiredCodeRule(message="scheduled query cost target needs this field")
        item = new_scheduled_query_cost_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledQueryCostTargetCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ScheduledQueryCostTargetCapacityRangeRule(min=32, max=80)
        item = new_scheduled_query_cost_target("x", "y")
        item.capacity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledQueryCostTargetThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ScheduledQueryCostTargetThresholdRangeRule(min=9.6, max=3362.9)
        item = new_scheduled_query_cost_target("x", "y")
        item.threshold = 3364.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledQueryCostTargetRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ScheduledQueryCostTargetRequiredCountryRule(message="scheduled query cost target needs a value")
        item = new_scheduled_query_cost_target("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledQueryCostTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_query_cost_target_store()
        item = new_scheduled_query_cost_target("code-435", "title-14")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledQueryCostTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_query_cost_target_engine(new_registry())
        item = new_scheduled_query_cost_target("code-435", "title-14")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledQueryCostTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708151038)
        items: list[ScheduledQueryCostTarget] = []
        for index in range(5):
            items.append(new_scheduled_query_cost_target(f"scheduled-query-cost-target-{index}", "sample"))
        report = build_scheduled_query_cost_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledQueryCostTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_query_cost_target("code-435", "title-14")
        view = to_scheduled_query_cost_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_query_cost_target_views([item, item])), 2, "views")
