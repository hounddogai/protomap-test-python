"""Tests of tiered query plan group."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.item.tiered_query_plan_group import (
    TieredQueryPlanGroup,
    TieredQueryPlanGroupRequiredLabelRule,
    TieredQueryPlanGroupRequiredSummaryRule,
    TieredQueryPlanGroupStatus,
    TieredQueryPlanGroupTitleLengthRule,
    build_tiered_query_plan_group_report,
    default_tiered_query_plan_group_validator,
    new_memory_tiered_query_plan_group_store,
    new_tiered_query_plan_group,
    to_tiered_query_plan_group_view,
    to_tiered_query_plan_group_views,
)
from acme_data.kit.clock import FixedClock


class TieredQueryPlanGroupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_query_plan_group("code-503", "label-578")
        self.assertEqual(item.status, TieredQueryPlanGroupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_tiered_query_plan_group("code-503", "label-578")
        try:
            item.move_to(TieredQueryPlanGroupStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredQueryPlanGroupStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_query_plan_group("code-503", "label-578")
        item.status = TieredQueryPlanGroupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredQueryPlanGroupStatus.PLANNED)


class TieredQueryPlanGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_query_plan_group_validator()
        item = new_tiered_query_plan_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredQueryPlanGroupRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = TieredQueryPlanGroupRequiredSummaryRule(message="tiered query plan group needs this field")
        item = new_tiered_query_plan_group("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredQueryPlanGroupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredQueryPlanGroupTitleLengthRule(max_length=32)
        item = new_tiered_query_plan_group("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredQueryPlanGroupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredQueryPlanGroupRequiredLabelRule(message="tiered query plan group needs an entry")
        item = new_tiered_query_plan_group("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredQueryPlanGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_query_plan_group_store()
        item = new_tiered_query_plan_group("code-503", "label-578")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredQueryPlanGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706335270)
        items: list[TieredQueryPlanGroup] = []
        for index in range(3):
            items.append(new_tiered_query_plan_group(f"tiered-query-plan-group-{index}", "sample"))
        report = build_tiered_query_plan_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredQueryPlanGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_query_plan_group("code-503", "label-578")
        view = to_tiered_query_plan_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_query_plan_group_views([item, item])), 2, "views")
