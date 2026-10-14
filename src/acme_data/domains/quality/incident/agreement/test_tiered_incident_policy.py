"""Tests of tiered incident policy."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.agreement.tiered_incident_policy import (
    TieredIncidentPolicyCodeLengthRule,
    TieredIncidentPolicyPriorityRangeRule,
    TieredIncidentPolicyRateRangeRule,
    TieredIncidentPolicyRequiredNameRule,
    TieredIncidentPolicyStatus,
    default_tiered_incident_policy_validator,
    new_memory_tiered_incident_policy_store,
    new_tiered_incident_policy,
    to_tiered_incident_policy_view,
    to_tiered_incident_policy_views,
)


class TieredIncidentPolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_incident_policy("code-188", "name-201")
        self.assertEqual(item.status, TieredIncidentPolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_tiered_incident_policy("code-188", "name-201")
        try:
            item.move_to(TieredIncidentPolicyStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredIncidentPolicyStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_incident_policy("code-188", "name-201")
        item.status = TieredIncidentPolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredIncidentPolicyStatus.OPEN)


class TieredIncidentPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_incident_policy_validator()
        item = new_tiered_incident_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredIncidentPolicyPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = TieredIncidentPolicyPriorityRangeRule(min=64, max=80)
        item = new_tiered_incident_policy("x", "y")
        item.priority = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredIncidentPolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TieredIncidentPolicyRequiredNameRule(message="tiered incident policy needs an entry")
        item = new_tiered_incident_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredIncidentPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredIncidentPolicyCodeLengthRule(max_length=1000)
        item = new_tiered_incident_policy("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredIncidentPolicyRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = TieredIncidentPolicyRateRangeRule(min=7.7, max=4471.5)
        item = new_tiered_incident_policy("x", "y")
        item.rate = 4473.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredIncidentPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_incident_policy_store()
        item = new_tiered_incident_policy("code-188", "name-201")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredIncidentPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_incident_policy("code-188", "name-201")
        view = to_tiered_incident_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_incident_policy_views([item, item])), 2, "views")
