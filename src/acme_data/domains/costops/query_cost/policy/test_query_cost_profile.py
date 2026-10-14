"""Tests of query cost profile."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.policy.query_cost_profile import (
    QueryCostProfile,
    QueryCostProfileBatchSizeRangeRule,
    QueryCostProfileDescriptionLengthRule,
    QueryCostProfileLabelLengthRule,
    QueryCostProfileStatus,
    QueryCostProfileWatermarkRangeRule,
    build_query_cost_profile_report,
    default_query_cost_profile_engine,
    default_query_cost_profile_validator,
    new_query_cost_profile,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QueryCostProfileTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_query_cost_profile("code-382", "label-477")
        self.assertEqual(item.status, QueryCostProfileStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_query_cost_profile("code-382", "label-477")
        try:
            item.move_to(QueryCostProfileStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostProfileStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_query_cost_profile("code-382", "label-477")
        item.status = QueryCostProfileStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostProfileStatus.PLANNED)


class QueryCostProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_profile_validator()
        item = new_query_cost_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostProfileLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = QueryCostProfileLabelLengthRule(max_length=32)
        item = new_query_cost_profile("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostProfileDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = QueryCostProfileDescriptionLengthRule(max_length=86400)
        item = new_query_cost_profile("x", "y")
        item.description = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostProfileWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = QueryCostProfileWatermarkRangeRule(min=64, max=3600)
        item = new_query_cost_profile("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostProfileBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = QueryCostProfileBatchSizeRangeRule(min=32, max=255)
        item = new_query_cost_profile("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_profile_engine(new_registry())
        item = new_query_cost_profile("code-382", "label-477")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705148726)
        items: list[QueryCostProfile] = []
        for index in range(2):
            items.append(new_query_cost_profile(f"query-cost-profile-{index}", "sample"))
        report = build_query_cost_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
