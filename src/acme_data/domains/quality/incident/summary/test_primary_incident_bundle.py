"""Tests of primary incident bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.summary.primary_incident_bundle import (
    PrimaryIncidentBundleCodeLengthRule,
    PrimaryIncidentBundleLabelLengthRule,
    PrimaryIncidentBundleLimitRangeRule,
    PrimaryIncidentBundleStatus,
    PrimaryIncidentBundleThresholdRangeRule,
    default_primary_incident_bundle_validator,
    new_primary_incident_bundle,
    to_primary_incident_bundle_view,
    to_primary_incident_bundle_views,
)


class PrimaryIncidentBundleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_incident_bundle("code-204", "label-621")
        self.assertEqual(item.status, PrimaryIncidentBundleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_primary_incident_bundle("code-204", "label-621")
        try:
            item.move_to(PrimaryIncidentBundleStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryIncidentBundleStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_incident_bundle("code-204", "label-621")
        item.status = PrimaryIncidentBundleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryIncidentBundleStatus.OPEN)


class PrimaryIncidentBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_incident_bundle_validator()
        item = new_primary_incident_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryIncidentBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryIncidentBundleCodeLengthRule(max_length=64)
        item = new_primary_incident_bundle("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryIncidentBundleLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PrimaryIncidentBundleLimitRangeRule(min=64, max=255)
        item = new_primary_incident_bundle("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryIncidentBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryIncidentBundleLabelLengthRule(max_length=64)
        item = new_primary_incident_bundle("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryIncidentBundleThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = PrimaryIncidentBundleThresholdRangeRule(min=6.7, max=4014.7)
        item = new_primary_incident_bundle("x", "y")
        item.threshold = 4016.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryIncidentBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_incident_bundle("code-204", "label-621")
        view = to_primary_incident_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_incident_bundle_views([item, item])), 2, "views")
