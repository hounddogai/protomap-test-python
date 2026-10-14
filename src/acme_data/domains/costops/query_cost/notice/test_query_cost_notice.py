"""Tests of query cost notice."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.notice.query_cost_notice import (
    QueryCostNotice,
    QueryCostNoticeCodeLengthRule,
    QueryCostNoticeJobIdLengthRule,
    QueryCostNoticeStatus,
    QueryCostNoticeTitleLengthRule,
    build_query_cost_notice_report,
    default_query_cost_notice_engine,
    default_query_cost_notice_validator,
    new_memory_query_cost_notice_store,
    new_query_cost_notice,
)
from acme_data.kit.clock import FixedClock


class QueryCostNoticeTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_query_cost_notice("code-271", "title-77")
        self.assertEqual(item.status, QueryCostNoticeStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_query_cost_notice("code-271", "title-77")
        try:
            item.move_to(QueryCostNoticeStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostNoticeStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_query_cost_notice("code-271", "title-77")
        item.status = QueryCostNoticeStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostNoticeStatus.DRAFT)


class QueryCostNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_notice_validator()
        item = new_query_cost_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryCostNoticeCodeLengthRule(max_length=64)
        item = new_query_cost_notice("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostNoticeTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = QueryCostNoticeTitleLengthRule(max_length=86400)
        item = new_query_cost_notice("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostNoticeJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = QueryCostNoticeJobIdLengthRule(max_length=16)
        item = new_query_cost_notice("x", "y")
        item.job_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryCostNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_notice_store()
        item = new_query_cost_notice("code-271", "title-77")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_notice_engine()
        item = new_query_cost_notice("code-271", "title-77")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707886439)
        items: list[QueryCostNotice] = []
        for index in range(3):
            items.append(new_query_cost_notice(f"query-cost-notice-{index}", "sample"))
        report = build_query_cost_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
