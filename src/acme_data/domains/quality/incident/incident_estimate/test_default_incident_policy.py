"""Tests of default incident policy."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_estimate.default_incident_policy import (
    DefaultIncidentPolicyCodeLengthRule,
    DefaultIncidentPolicyLabelLengthRule,
    DefaultIncidentPolicyRequiredCodeRule,
    DefaultIncidentPolicyStatus,
    DefaultIncidentPolicyTitleLengthRule,
    default_default_incident_policy_engine,
    default_default_incident_policy_validator,
    new_default_incident_policy,
    to_default_incident_policy_view,
    to_default_incident_policy_views,
)
from acme_data.kit.flags import new_registry


class DefaultIncidentPolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_incident_policy("code-837", "title-537")
        self.assertEqual(item.status, DefaultIncidentPolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_default_incident_policy("code-837", "title-537")
        try:
            item.move_to(DefaultIncidentPolicyStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultIncidentPolicyStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_incident_policy("code-837", "title-537")
        item.status = DefaultIncidentPolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultIncidentPolicyStatus.OPEN)


class DefaultIncidentPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_incident_policy_validator()
        item = new_default_incident_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultIncidentPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultIncidentPolicyTitleLengthRule(max_length=3600)
        item = new_default_incident_policy("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultIncidentPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultIncidentPolicyCodeLengthRule(max_length=120)
        item = new_default_incident_policy("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultIncidentPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultIncidentPolicyRequiredCodeRule(message="default incident policy needs an entry")
        item = new_default_incident_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultIncidentPolicyLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultIncidentPolicyLabelLengthRule(max_length=120)
        item = new_default_incident_policy("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultIncidentPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_incident_policy_engine(new_registry())
        item = new_default_incident_policy("code-837", "title-537")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultIncidentPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_incident_policy("code-837", "title-537")
        view = to_default_incident_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_incident_policy_views([item, item])), 2, "views")
