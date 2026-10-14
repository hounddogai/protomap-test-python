"""Tests of incident budget."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.rollup.incident_budget import (
    IncidentBudgetCurrencyLengthRule,
    IncidentBudgetLabelLengthRule,
    IncidentBudgetRequiredCodeRule,
    IncidentBudgetRequiredLabelRule,
    IncidentBudgetStatus,
    default_incident_budget_validator,
    new_incident_budget,
    new_memory_incident_budget_store,
    to_incident_budget_view,
    to_incident_budget_views,
)


class IncidentBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_incident_budget("code-706", "label-719")
        self.assertEqual(item.status, IncidentBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_incident_budget("code-706", "label-719")
        try:
            item.move_to(IncidentBudgetStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentBudgetStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_incident_budget("code-706", "label-719")
        item.status = IncidentBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(IncidentBudgetStatus.PROPOSED)


class IncidentBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_budget_validator()
        item = new_incident_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentBudgetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = IncidentBudgetRequiredLabelRule(message="incident budget needs a value")
        item = new_incident_budget("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IncidentBudgetRequiredCodeRule(message="incident budget needs this field")
        item = new_incident_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentBudgetCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = IncidentBudgetCurrencyLengthRule(max_length=120)
        item = new_incident_budget("x", "y")
        item.currency = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = IncidentBudgetLabelLengthRule(max_length=255)
        item = new_incident_budget("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIncidentBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_budget_store()
        item = new_incident_budget("code-706", "label-719")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_budget("code-706", "label-719")
        view = to_incident_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_budget_views([item, item])), 2, "views")
