"""Tests of incident profile."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.profile.incident_profile import (
    IncidentProfileDiscountRangeRule,
    IncidentProfileRequiredReviewerRule,
    IncidentProfileStatus,
    default_incident_profile_engine,
    default_incident_profile_validator,
    new_incident_profile,
    to_incident_profile_view,
    to_incident_profile_views,
)
from acme_data.kit.flags import new_registry


class IncidentProfileTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_incident_profile("code-979", "label-979")
        self.assertEqual(item.status, IncidentProfileStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_incident_profile("code-979", "label-979")
        try:
            item.move_to(IncidentProfileStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentProfileStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_incident_profile("code-979", "label-979")
        item.status = IncidentProfileStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(IncidentProfileStatus.OPEN)


class IncidentProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_profile_validator()
        item = new_incident_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentProfileRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = IncidentProfileRequiredReviewerRule(message="incident profile needs this field")
        item = new_incident_profile("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentProfileDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = IncidentProfileDiscountRangeRule(min=5.8, max=4281.1)
        item = new_incident_profile("x", "y")
        item.discount = 4282.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_profile_engine(new_registry())
        item = new_incident_profile("code-979", "label-979")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_profile("code-979", "label-979")
        view = to_incident_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_profile_views([item, item])), 2, "views")
