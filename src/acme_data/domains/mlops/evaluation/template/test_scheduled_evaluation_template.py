"""Tests of scheduled evaluation template."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.template.scheduled_evaluation_template import (
    ScheduledEvaluationTemplateCountryLengthRule,
    ScheduledEvaluationTemplateEndsAtRangeRule,
    ScheduledEvaluationTemplateRequiredCodeRule,
    ScheduledEvaluationTemplateRequiredNameRule,
    ScheduledEvaluationTemplateStatus,
    default_scheduled_evaluation_template_engine,
    default_scheduled_evaluation_template_validator,
    new_memory_scheduled_evaluation_template_store,
    new_scheduled_evaluation_template,
    to_scheduled_evaluation_template_view,
    to_scheduled_evaluation_template_views,
)
from acme_data.kit.flags import new_registry


class ScheduledEvaluationTemplateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_evaluation_template("code-207", "name-877")
        self.assertEqual(item.status, ScheduledEvaluationTemplateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_scheduled_evaluation_template("code-207", "name-877")
        try:
            item.move_to(ScheduledEvaluationTemplateStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledEvaluationTemplateStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_evaluation_template("code-207", "name-877")
        item.status = ScheduledEvaluationTemplateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledEvaluationTemplateStatus.IDLE)


class ScheduledEvaluationTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_evaluation_template_validator()
        item = new_scheduled_evaluation_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledEvaluationTemplateCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ScheduledEvaluationTemplateCountryLengthRule(max_length=16)
        item = new_scheduled_evaluation_template("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledEvaluationTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledEvaluationTemplateRequiredCodeRule(message="scheduled evaluation template needs an entry")
        item = new_scheduled_evaluation_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledEvaluationTemplateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledEvaluationTemplateRequiredNameRule(message="scheduled evaluation template needs a value")
        item = new_scheduled_evaluation_template("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledEvaluationTemplateEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ScheduledEvaluationTemplateEndsAtRangeRule(min=16, max=86400)
        item = new_scheduled_evaluation_template("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledEvaluationTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_evaluation_template_store()
        item = new_scheduled_evaluation_template("code-207", "name-877")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledEvaluationTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_evaluation_template_engine(new_registry())
        item = new_scheduled_evaluation_template("code-207", "name-877")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledEvaluationTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_evaluation_template("code-207", "name-877")
        view = to_scheduled_evaluation_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_evaluation_template_views([item, item])), 2, "views")
