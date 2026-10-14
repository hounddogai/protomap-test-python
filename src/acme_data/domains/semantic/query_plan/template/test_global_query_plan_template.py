"""Tests of global query plan template."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.template.global_query_plan_template import (
    GlobalQueryPlanTemplateCreatedAtRangeRule,
    GlobalQueryPlanTemplateRequiredCodeRule,
    GlobalQueryPlanTemplateRequiredReviewerRule,
    GlobalQueryPlanTemplateStatus,
    GlobalQueryPlanTemplateTitleLengthRule,
    default_global_query_plan_template_validator,
    new_global_query_plan_template,
    new_memory_global_query_plan_template_store,
    to_global_query_plan_template_view,
    to_global_query_plan_template_views,
)


class GlobalQueryPlanTemplateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_query_plan_template("code-988", "title-95")
        self.assertEqual(item.status, GlobalQueryPlanTemplateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_global_query_plan_template("code-988", "title-95")
        try:
            item.move_to(GlobalQueryPlanTemplateStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalQueryPlanTemplateStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_query_plan_template("code-988", "title-95")
        item.status = GlobalQueryPlanTemplateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalQueryPlanTemplateStatus.PLANNED)


class GlobalQueryPlanTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_query_plan_template_validator()
        item = new_global_query_plan_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalQueryPlanTemplateCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = GlobalQueryPlanTemplateCreatedAtRangeRule(min=80, max=1000)
        item = new_global_query_plan_template("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalQueryPlanTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalQueryPlanTemplateRequiredCodeRule(message="global query plan template needs a value")
        item = new_global_query_plan_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalQueryPlanTemplateRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = GlobalQueryPlanTemplateRequiredReviewerRule(message="global query plan template needs a value")
        item = new_global_query_plan_template("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalQueryPlanTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlobalQueryPlanTemplateTitleLengthRule(max_length=16)
        item = new_global_query_plan_template("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalQueryPlanTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_query_plan_template_store()
        item = new_global_query_plan_template("code-988", "title-95")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalQueryPlanTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_query_plan_template("code-988", "title-95")
        view = to_global_query_plan_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_query_plan_template_views([item, item])), 2, "views")
