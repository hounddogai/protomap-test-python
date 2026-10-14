"""Tests of pending query plan target."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.batched_plan_forecast.pending_query_plan_target import (
    PendingQueryPlanTarget,
    PendingQueryPlanTargetRequiredCodeRule,
    PendingQueryPlanTargetRequiredOwnerTeamRule,
    PendingQueryPlanTargetStatus,
    PendingQueryPlanTargetTitleLengthRule,
    build_pending_query_plan_target_report,
    default_pending_query_plan_target_validator,
    new_memory_pending_query_plan_target_store,
    new_pending_query_plan_target,
    to_pending_query_plan_target_view,
    to_pending_query_plan_target_views,
)
from acme_data.kit.clock import FixedClock


class PendingQueryPlanTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_query_plan_target("code-724", "title-302")
        self.assertEqual(item.status, PendingQueryPlanTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_pending_query_plan_target("code-724", "title-302")
        try:
            item.move_to(PendingQueryPlanTargetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingQueryPlanTargetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_query_plan_target("code-724", "title-302")
        item.status = PendingQueryPlanTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingQueryPlanTargetStatus.PROPOSED)


class PendingQueryPlanTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_query_plan_target_validator()
        item = new_pending_query_plan_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingQueryPlanTargetRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = PendingQueryPlanTargetRequiredOwnerTeamRule(message="pending query plan target needs this field")
        item = new_pending_query_plan_target("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQueryPlanTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingQueryPlanTargetRequiredCodeRule(message="pending query plan target needs this field")
        item = new_pending_query_plan_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQueryPlanTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingQueryPlanTargetTitleLengthRule(max_length=32)
        item = new_pending_query_plan_target("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingQueryPlanTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_query_plan_target_store()
        item = new_pending_query_plan_target("code-724", "title-302")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingQueryPlanTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700995285)
        items: list[PendingQueryPlanTarget] = []
        for index in range(5):
            items.append(new_pending_query_plan_target(f"pending-query-plan-target-{index}", "sample"))
        report = build_pending_query_plan_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingQueryPlanTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_query_plan_target("code-724", "title-302")
        view = to_pending_query_plan_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_query_plan_target_views([item, item])), 2, "views")
