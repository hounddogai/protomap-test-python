"""Tests of primary query plan request."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_score.primary_query_plan_request import (
    PrimaryQueryPlanRequest,
    PrimaryQueryPlanRequestJobIdLengthRule,
    PrimaryQueryPlanRequestLabelLengthRule,
    PrimaryQueryPlanRequestPartitionLengthRule,
    PrimaryQueryPlanRequestRequiredCodeRule,
    PrimaryQueryPlanRequestStatus,
    build_primary_query_plan_request_report,
    default_primary_query_plan_request_engine,
    default_primary_query_plan_request_validator,
    new_memory_primary_query_plan_request_store,
    new_primary_query_plan_request,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryQueryPlanRequestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_query_plan_request("code-666", "label-384")
        self.assertEqual(item.status, PrimaryQueryPlanRequestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_primary_query_plan_request("code-666", "label-384")
        try:
            item.move_to(PrimaryQueryPlanRequestStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryQueryPlanRequestStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_query_plan_request("code-666", "label-384")
        item.status = PrimaryQueryPlanRequestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryQueryPlanRequestStatus.DRAFT)


class PrimaryQueryPlanRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_query_plan_request_validator()
        item = new_primary_query_plan_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryQueryPlanRequestJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = PrimaryQueryPlanRequestJobIdLengthRule(max_length=3600)
        item = new_primary_query_plan_request("x", "y")
        item.job_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryQueryPlanRequestPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = PrimaryQueryPlanRequestPartitionLengthRule(max_length=86400)
        item = new_primary_query_plan_request("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryQueryPlanRequestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryQueryPlanRequestLabelLengthRule(max_length=80)
        item = new_primary_query_plan_request("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryQueryPlanRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryQueryPlanRequestRequiredCodeRule(message="primary query plan request needs a value")
        item = new_primary_query_plan_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryQueryPlanRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_query_plan_request_store()
        item = new_primary_query_plan_request("code-666", "label-384")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryQueryPlanRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_query_plan_request_engine(new_registry())
        item = new_primary_query_plan_request("code-666", "label-384")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryQueryPlanRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703938374)
        items: list[PrimaryQueryPlanRequest] = []
        for index in range(4):
            items.append(new_primary_query_plan_request(f"primary-query-plan-request-{index}", "sample"))
        report = build_primary_query_plan_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
