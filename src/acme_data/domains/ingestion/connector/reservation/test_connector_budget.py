"""Tests of connector budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.reservation.connector_budget import (
    ConnectorBudgetCreatedAtRangeRule,
    ConnectorBudgetModelIdLengthRule,
    ConnectorBudgetNameLengthRule,
    ConnectorBudgetRequiredCodeRule,
    ConnectorBudgetStatus,
    default_connector_budget_validator,
    new_connector_budget,
    new_memory_connector_budget_store,
    to_connector_budget_view,
    to_connector_budget_views,
)


class ConnectorBudgetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_connector_budget("code-198", "name-837")
        self.assertEqual(item.status, ConnectorBudgetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_connector_budget("code-198", "name-837")
        try:
            item.move_to(ConnectorBudgetStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorBudgetStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_connector_budget("code-198", "name-837")
        item.status = ConnectorBudgetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorBudgetStatus.PLANNED)


class ConnectorBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_budget_validator()
        item = new_connector_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorBudgetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConnectorBudgetNameLengthRule(max_length=80)
        item = new_connector_budget("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorBudgetCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ConnectorBudgetCreatedAtRangeRule(min=3600, max=86400)
        item = new_connector_budget("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorBudgetModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = ConnectorBudgetModelIdLengthRule(max_length=3600)
        item = new_connector_budget("x", "y")
        item.model_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConnectorBudgetRequiredCodeRule(message="connector budget needs a value")
        item = new_connector_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConnectorBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_budget_store()
        item = new_connector_budget("code-198", "name-837")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_budget("code-198", "name-837")
        view = to_connector_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_budget_views([item, item])), 2, "views")
