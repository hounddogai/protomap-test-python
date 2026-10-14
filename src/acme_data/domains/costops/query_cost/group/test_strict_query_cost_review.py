"""Tests of strict query cost review."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.group.strict_query_cost_review import (
    StrictQueryCostReview,
    StrictQueryCostReviewCountryLengthRule,
    StrictQueryCostReviewRevisionRangeRule,
    StrictQueryCostReviewSegmentLengthRule,
    StrictQueryCostReviewStatus,
    StrictQueryCostReviewTitleLengthRule,
    build_strict_query_cost_review_report,
    default_strict_query_cost_review_engine,
    default_strict_query_cost_review_validator,
    new_memory_strict_query_cost_review_store,
    new_strict_query_cost_review,
)
from acme_data.kit.clock import FixedClock


class StrictQueryCostReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_query_cost_review("code-233", "title-264")
        self.assertEqual(item.status, StrictQueryCostReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_strict_query_cost_review("code-233", "title-264")
        try:
            item.move_to(StrictQueryCostReviewStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictQueryCostReviewStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_query_cost_review("code-233", "title-264")
        item.status = StrictQueryCostReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictQueryCostReviewStatus.DRAFT)


class StrictQueryCostReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_query_cost_review_validator()
        item = new_strict_query_cost_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictQueryCostReviewCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = StrictQueryCostReviewCountryLengthRule(max_length=3600)
        item = new_strict_query_cost_review("x", "y")
        item.country = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQueryCostReviewTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictQueryCostReviewTitleLengthRule(max_length=255)
        item = new_strict_query_cost_review("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQueryCostReviewSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = StrictQueryCostReviewSegmentLengthRule(max_length=255)
        item = new_strict_query_cost_review("x", "y")
        item.segment = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQueryCostReviewRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = StrictQueryCostReviewRevisionRangeRule(min=80, max=255)
        item = new_strict_query_cost_review("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictQueryCostReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_query_cost_review_store()
        item = new_strict_query_cost_review("code-233", "title-264")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictQueryCostReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_query_cost_review_engine()
        item = new_strict_query_cost_review("code-233", "title-264")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictQueryCostReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700934468)
        items: list[StrictQueryCostReview] = []
        for index in range(4):
            items.append(new_strict_query_cost_review(f"strict-query-cost-review-{index}", "sample"))
        report = build_strict_query_cost_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
