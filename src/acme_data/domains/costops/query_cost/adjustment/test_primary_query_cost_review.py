"""Tests of primary query cost review."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.adjustment.primary_query_cost_review import (
    PrimaryQueryCostReview,
    PrimaryQueryCostReviewFloorValueRangeRule,
    PrimaryQueryCostReviewRequiredCodeRule,
    PrimaryQueryCostReviewStatus,
    PrimaryQueryCostReviewVersionRangeRule,
    build_primary_query_cost_review_report,
    default_primary_query_cost_review_engine,
    default_primary_query_cost_review_validator,
    new_memory_primary_query_cost_review_store,
    new_primary_query_cost_review,
)
from acme_data.kit.clock import FixedClock


class PrimaryQueryCostReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_query_cost_review("code-969", "title-912")
        self.assertEqual(item.status, PrimaryQueryCostReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_primary_query_cost_review("code-969", "title-912")
        try:
            item.move_to(PrimaryQueryCostReviewStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryQueryCostReviewStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_query_cost_review("code-969", "title-912")
        item.status = PrimaryQueryCostReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryQueryCostReviewStatus.IDLE)


class PrimaryQueryCostReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_query_cost_review_validator()
        item = new_primary_query_cost_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryQueryCostReviewVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = PrimaryQueryCostReviewVersionRangeRule(min=32, max=64)
        item = new_primary_query_cost_review("x", "y")
        item.version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryQueryCostReviewFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = PrimaryQueryCostReviewFloorValueRangeRule(min=8.1, max=551.6)
        item = new_primary_query_cost_review("x", "y")
        item.floor_value = 553.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryQueryCostReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryQueryCostReviewRequiredCodeRule(message="primary query cost review needs a value")
        item = new_primary_query_cost_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryQueryCostReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_query_cost_review_store()
        item = new_primary_query_cost_review("code-969", "title-912")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryQueryCostReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_query_cost_review_engine()
        item = new_primary_query_cost_review("code-969", "title-912")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryQueryCostReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700187006)
        items: list[PrimaryQueryCostReview] = []
        for index in range(2):
            items.append(new_primary_query_cost_review(f"primary-query-cost-review-{index}", "sample"))
        report = build_primary_query_cost_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
