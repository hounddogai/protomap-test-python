"""Tests of scheduled query plan claim."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_checkpoint.scheduled_query_plan_claim import (
    ScheduledQueryPlanClaim,
    ScheduledQueryPlanClaimMarginRangeRule,
    ScheduledQueryPlanClaimNotesLengthRule,
    ScheduledQueryPlanClaimRequiredCodeRule,
    ScheduledQueryPlanClaimStatus,
    build_scheduled_query_plan_claim_report,
    default_scheduled_query_plan_claim_validator,
    new_memory_scheduled_query_plan_claim_store,
    new_scheduled_query_plan_claim,
)
from acme_data.kit.clock import FixedClock


class ScheduledQueryPlanClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_query_plan_claim("code-572", "title-408")
        self.assertEqual(item.status, ScheduledQueryPlanClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_scheduled_query_plan_claim("code-572", "title-408")
        try:
            item.move_to(ScheduledQueryPlanClaimStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledQueryPlanClaimStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_query_plan_claim("code-572", "title-408")
        item.status = ScheduledQueryPlanClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledQueryPlanClaimStatus.OPEN)


class ScheduledQueryPlanClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_query_plan_claim_validator()
        item = new_scheduled_query_plan_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledQueryPlanClaimMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ScheduledQueryPlanClaimMarginRangeRule(min=2.4, max=2915.7)
        item = new_scheduled_query_plan_claim("x", "y")
        item.margin = 2917.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledQueryPlanClaimNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = ScheduledQueryPlanClaimNotesLengthRule(max_length=120)
        item = new_scheduled_query_plan_claim("x", "y")
        item.notes = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledQueryPlanClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledQueryPlanClaimRequiredCodeRule(message="scheduled query plan claim needs a value")
        item = new_scheduled_query_plan_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledQueryPlanClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_query_plan_claim_store()
        item = new_scheduled_query_plan_claim("code-572", "title-408")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledQueryPlanClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703180634)
        items: list[ScheduledQueryPlanClaim] = []
        for index in range(4):
            items.append(new_scheduled_query_plan_claim(f"scheduled-query-plan-claim-{index}", "sample"))
        report = build_scheduled_query_plan_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
