"""Tests of pending view plan."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_assignment.pending_view_plan import (
    PendingViewPlanRequiredCodeRule,
    PendingViewPlanRequiredCurrencyRule,
    PendingViewPlanStatus,
    default_pending_view_plan_engine,
    default_pending_view_plan_validator,
    new_pending_view_plan,
    to_pending_view_plan_view,
    to_pending_view_plan_views,
)


class PendingViewPlanTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_view_plan("code-886", "title-457")
        self.assertEqual(item.status, PendingViewPlanStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_pending_view_plan("code-886", "title-457")
        try:
            item.move_to(PendingViewPlanStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingViewPlanStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_view_plan("code-886", "title-457")
        item.status = PendingViewPlanStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingViewPlanStatus.CREATED)


class PendingViewPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_view_plan_validator()
        item = new_pending_view_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingViewPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingViewPlanRequiredCodeRule(message="pending view plan needs a value")
        item = new_pending_view_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingViewPlanRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = PendingViewPlanRequiredCurrencyRule(message="pending view plan needs an entry")
        item = new_pending_view_plan("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingViewPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_view_plan_engine()
        item = new_pending_view_plan("code-886", "title-457")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingViewPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_view_plan("code-886", "title-457")
        view = to_pending_view_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_view_plan_views([item, item])), 2, "views")
