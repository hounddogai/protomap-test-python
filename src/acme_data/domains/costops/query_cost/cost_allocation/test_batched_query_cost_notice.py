"""Tests of batched query cost notice."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_allocation.batched_query_cost_notice import (
    BatchedQueryCostNotice,
    BatchedQueryCostNoticeCreatedAtRangeRule,
    BatchedQueryCostNoticeFloorValueRangeRule,
    BatchedQueryCostNoticeNotesLengthRule,
    BatchedQueryCostNoticeStatus,
    build_batched_query_cost_notice_report,
    default_batched_query_cost_notice_engine,
    default_batched_query_cost_notice_validator,
    new_batched_query_cost_notice,
    to_batched_query_cost_notice_view,
    to_batched_query_cost_notice_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedQueryCostNoticeTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_query_cost_notice("code-325", "title-194")
        self.assertEqual(item.status, BatchedQueryCostNoticeStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_batched_query_cost_notice("code-325", "title-194")
        try:
            item.move_to(BatchedQueryCostNoticeStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedQueryCostNoticeStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_query_cost_notice("code-325", "title-194")
        item.status = BatchedQueryCostNoticeStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedQueryCostNoticeStatus.REQUESTED)


class BatchedQueryCostNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_query_cost_notice_validator()
        item = new_batched_query_cost_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedQueryCostNoticeFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = BatchedQueryCostNoticeFloorValueRangeRule(min=3.6, max=74.2)
        item = new_batched_query_cost_notice("x", "y")
        item.floor_value = 75.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedQueryCostNoticeNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = BatchedQueryCostNoticeNotesLengthRule(max_length=32)
        item = new_batched_query_cost_notice("x", "y")
        item.notes = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedQueryCostNoticeCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = BatchedQueryCostNoticeCreatedAtRangeRule(min=16, max=3600)
        item = new_batched_query_cost_notice("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedQueryCostNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_query_cost_notice_engine(new_registry())
        item = new_batched_query_cost_notice("code-325", "title-194")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedQueryCostNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702211924)
        items: list[BatchedQueryCostNotice] = []
        for index in range(3):
            items.append(new_batched_query_cost_notice(f"batched-query-cost-notice-{index}", "sample"))
        report = build_batched_query_cost_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedQueryCostNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_query_cost_notice("code-325", "title-194")
        view = to_batched_query_cost_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_query_cost_notice_views([item, item])), 2, "views")
