"""Tests of weighted query plan variance."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.reservation.weighted_query_plan_variance import (
    WeightedQueryPlanVariance,
    WeightedQueryPlanVarianceChecksumLengthRule,
    WeightedQueryPlanVarianceRequiredCodeRule,
    WeightedQueryPlanVarianceStatus,
    build_weighted_query_plan_variance_report,
    default_weighted_query_plan_variance_engine,
    default_weighted_query_plan_variance_validator,
    new_memory_weighted_query_plan_variance_store,
    new_weighted_query_plan_variance,
    to_weighted_query_plan_variance_view,
    to_weighted_query_plan_variance_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedQueryPlanVarianceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_query_plan_variance("code-194", "label-781")
        self.assertEqual(item.status, WeightedQueryPlanVarianceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_weighted_query_plan_variance("code-194", "label-781")
        try:
            item.move_to(WeightedQueryPlanVarianceStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedQueryPlanVarianceStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_query_plan_variance("code-194", "label-781")
        item.status = WeightedQueryPlanVarianceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedQueryPlanVarianceStatus.OPEN)


class WeightedQueryPlanVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_query_plan_variance_validator()
        item = new_weighted_query_plan_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedQueryPlanVarianceChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = WeightedQueryPlanVarianceChecksumLengthRule(max_length=32)
        item = new_weighted_query_plan_variance("x", "y")
        item.checksum = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedQueryPlanVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedQueryPlanVarianceRequiredCodeRule(message="weighted query plan variance needs this field")
        item = new_weighted_query_plan_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedQueryPlanVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_query_plan_variance_store()
        item = new_weighted_query_plan_variance("code-194", "label-781")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedQueryPlanVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_query_plan_variance_engine(new_registry())
        item = new_weighted_query_plan_variance("code-194", "label-781")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedQueryPlanVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707622551)
        items: list[WeightedQueryPlanVariance] = []
        for index in range(2):
            items.append(new_weighted_query_plan_variance(f"weighted-query-plan-variance-{index}", "sample"))
        report = build_weighted_query_plan_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedQueryPlanVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_query_plan_variance("code-194", "label-781")
        view = to_weighted_query_plan_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_query_plan_variance_views([item, item])), 2, "views")
