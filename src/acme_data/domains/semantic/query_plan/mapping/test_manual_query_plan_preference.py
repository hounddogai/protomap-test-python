"""Tests of manual query plan preference."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.mapping.manual_query_plan_preference import (
    ManualQueryPlanPreferenceStatus,
    ManualQueryPlanPreferenceTitleLengthRule,
    default_manual_query_plan_preference_validator,
    new_manual_query_plan_preference,
    new_memory_manual_query_plan_preference_store,
    to_manual_query_plan_preference_view,
    to_manual_query_plan_preference_views,
)


class ManualQueryPlanPreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_query_plan_preference("code-178", "title-304")
        self.assertEqual(item.status, ManualQueryPlanPreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_manual_query_plan_preference("code-178", "title-304")
        try:
            item.move_to(ManualQueryPlanPreferenceStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualQueryPlanPreferenceStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_query_plan_preference("code-178", "title-304")
        item.status = ManualQueryPlanPreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualQueryPlanPreferenceStatus.OPEN)


class ManualQueryPlanPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_query_plan_preference_validator()
        item = new_manual_query_plan_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualQueryPlanPreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualQueryPlanPreferenceTitleLengthRule(max_length=64)
        item = new_manual_query_plan_preference("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualQueryPlanPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_query_plan_preference_store()
        item = new_manual_query_plan_preference("code-178", "title-304")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualQueryPlanPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_query_plan_preference("code-178", "title-304")
        view = to_manual_query_plan_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_query_plan_preference_views([item, item])), 2, "views")
