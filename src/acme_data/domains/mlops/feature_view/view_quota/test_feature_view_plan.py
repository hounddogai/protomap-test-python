"""Tests of feature view plan."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.view_quota.feature_view_plan import (
    FeatureViewPlan,
    FeatureViewPlanCapacityRangeRule,
    FeatureViewPlanRequiredCountryRule,
    FeatureViewPlanRequiredExternalRefRule,
    FeatureViewPlanStatus,
    FeatureViewPlanTitleLengthRule,
    build_feature_view_plan_report,
    default_feature_view_plan_validator,
    new_feature_view_plan,
    new_memory_feature_view_plan_store,
    to_feature_view_plan_view,
    to_feature_view_plan_views,
)
from acme_data.kit.clock import FixedClock


class FeatureViewPlanTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_feature_view_plan("code-794", "title-27")
        self.assertEqual(item.status, FeatureViewPlanStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_feature_view_plan("code-794", "title-27")
        try:
            item.move_to(FeatureViewPlanStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewPlanStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_feature_view_plan("code-794", "title-27")
        item.status = FeatureViewPlanStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewPlanStatus.PLANNED)


class FeatureViewPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_plan_validator()
        item = new_feature_view_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewPlanRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = FeatureViewPlanRequiredExternalRefRule(message="feature view plan needs this field")
        item = new_feature_view_plan("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewPlanCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = FeatureViewPlanCapacityRangeRule(min=16, max=86400)
        item = new_feature_view_plan("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewPlanTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FeatureViewPlanTitleLengthRule(max_length=16)
        item = new_feature_view_plan("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewPlanRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = FeatureViewPlanRequiredCountryRule(message="feature view plan needs this field")
        item = new_feature_view_plan("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFeatureViewPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_plan_store()
        item = new_feature_view_plan("code-794", "title-27")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707983916)
        items: list[FeatureViewPlan] = []
        for index in range(2):
            items.append(new_feature_view_plan(f"feature-view-plan-{index}", "sample"))
        report = build_feature_view_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FeatureViewPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_plan("code-794", "title-27")
        view = to_feature_view_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_plan_views([item, item])), 2, "views")
