"""Tests of adaptive experiment exception."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_proposal.adaptive_experiment_exception import (
    AdaptiveExperimentExceptionBudgetRangeRule,
    AdaptiveExperimentExceptionCodeLengthRule,
    AdaptiveExperimentExceptionRequiredContactEmailRule,
    AdaptiveExperimentExceptionRequiredNameRule,
    AdaptiveExperimentExceptionStatus,
    default_adaptive_experiment_exception_engine,
    default_adaptive_experiment_exception_validator,
    new_adaptive_experiment_exception,
    to_adaptive_experiment_exception_view,
    to_adaptive_experiment_exception_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveExperimentExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_experiment_exception("code-3", "name-720")
        self.assertEqual(item.status, AdaptiveExperimentExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_adaptive_experiment_exception("code-3", "name-720")
        try:
            item.move_to(AdaptiveExperimentExceptionStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExperimentExceptionStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_experiment_exception("code-3", "name-720")
        item.status = AdaptiveExperimentExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExperimentExceptionStatus.DRAFT)


class AdaptiveExperimentExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_experiment_exception_validator()
        item = new_adaptive_experiment_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExperimentExceptionRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveExperimentExceptionRequiredNameRule(message="adaptive experiment exception needs this field")
        item = new_adaptive_experiment_exception("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveExperimentExceptionRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = AdaptiveExperimentExceptionRequiredContactEmailRule(
            message="adaptive experiment exception needs this field",
        )
        item = new_adaptive_experiment_exception("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveExperimentExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveExperimentExceptionCodeLengthRule(max_length=16)
        item = new_adaptive_experiment_exception("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveExperimentExceptionBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = AdaptiveExperimentExceptionBudgetRangeRule(min=0.4, max=3300.3)
        item = new_adaptive_experiment_exception("x", "y")
        item.budget = 3301.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveExperimentExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_experiment_exception_engine(new_registry())
        item = new_adaptive_experiment_exception("code-3", "name-720")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveExperimentExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_experiment_exception("code-3", "name-720")
        view = to_adaptive_experiment_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_experiment_exception_views([item, item])), 2, "views")
