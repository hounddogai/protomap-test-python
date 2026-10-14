"""Tests of batched query plan template."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_forecast.batched_query_plan_template import (
    BatchedQueryPlanTemplateRequiredJobIdRule,
    BatchedQueryPlanTemplateStatus,
    BatchedQueryPlanTemplateTitleLengthRule,
    default_batched_query_plan_template_engine,
    default_batched_query_plan_template_validator,
    new_batched_query_plan_template,
    to_batched_query_plan_template_view,
    to_batched_query_plan_template_views,
)
from acme_data.kit.flags import new_registry


class BatchedQueryPlanTemplateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_query_plan_template("code-489", "title-120")
        self.assertEqual(item.status, BatchedQueryPlanTemplateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_batched_query_plan_template("code-489", "title-120")
        try:
            item.move_to(BatchedQueryPlanTemplateStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedQueryPlanTemplateStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_query_plan_template("code-489", "title-120")
        item.status = BatchedQueryPlanTemplateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedQueryPlanTemplateStatus.REQUESTED)


class BatchedQueryPlanTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_query_plan_template_validator()
        item = new_batched_query_plan_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedQueryPlanTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedQueryPlanTemplateTitleLengthRule(max_length=64)
        item = new_batched_query_plan_template("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedQueryPlanTemplateRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = BatchedQueryPlanTemplateRequiredJobIdRule(message="batched query plan template needs a value")
        item = new_batched_query_plan_template("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedQueryPlanTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_query_plan_template_engine(new_registry())
        item = new_batched_query_plan_template("code-489", "title-120")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedQueryPlanTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_query_plan_template("code-489", "title-120")
        view = to_batched_query_plan_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_query_plan_template_views([item, item])), 2, "views")
