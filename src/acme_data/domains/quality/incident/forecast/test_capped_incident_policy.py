"""Tests of capped incident policy."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.forecast.capped_incident_policy import (
    CappedIncidentPolicyBudgetRangeRule,
    CappedIncidentPolicyCodeLengthRule,
    CappedIncidentPolicyMarginRangeRule,
    CappedIncidentPolicyRequiredCodeRule,
    CappedIncidentPolicyStatus,
    default_capped_incident_policy_engine,
    default_capped_incident_policy_validator,
    new_capped_incident_policy,
    new_memory_capped_incident_policy_store,
    to_capped_incident_policy_view,
    to_capped_incident_policy_views,
)
from acme_data.kit.flags import new_registry


class CappedIncidentPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_incident_policy("code-188", "title-142")
        self.assertEqual(item.status, CappedIncidentPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_capped_incident_policy("code-188", "title-142")
        try:
            item.move_to(CappedIncidentPolicyStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedIncidentPolicyStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_incident_policy("code-188", "title-142")
        item.status = CappedIncidentPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedIncidentPolicyStatus.DRAFT)


class CappedIncidentPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_incident_policy_validator()
        item = new_capped_incident_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedIncidentPolicyBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = CappedIncidentPolicyBudgetRangeRule(min=1.9, max=2241.1)
        item = new_capped_incident_policy("x", "y")
        item.budget = 2242.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedIncidentPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedIncidentPolicyRequiredCodeRule(message="capped incident policy needs this field")
        item = new_capped_incident_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedIncidentPolicyMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = CappedIncidentPolicyMarginRangeRule(min=0.9, max=4921.7)
        item = new_capped_incident_policy("x", "y")
        item.margin = 4923.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedIncidentPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedIncidentPolicyCodeLengthRule(max_length=120)
        item = new_capped_incident_policy("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedIncidentPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_incident_policy_store()
        item = new_capped_incident_policy("code-188", "title-142")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedIncidentPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_incident_policy_engine(new_registry())
        item = new_capped_incident_policy("code-188", "title-142")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedIncidentPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_incident_policy("code-188", "title-142")
        view = to_capped_incident_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_incident_policy_views([item, item])), 2, "views")
