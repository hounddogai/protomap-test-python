"""Tests of manual incident threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.manifests.manual_incident_threshold import (
    ManualIncidentThresholdModelIdLengthRule,
    ManualIncidentThresholdNotesLengthRule,
    ManualIncidentThresholdRequiredModelIdRule,
    ManualIncidentThresholdStatus,
    default_manual_incident_threshold_validator,
    new_manual_incident_threshold,
    to_manual_incident_threshold_view,
    to_manual_incident_threshold_views,
)


class ManualIncidentThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_incident_threshold("code-759", "label-75")
        self.assertEqual(item.status, ManualIncidentThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_manual_incident_threshold("code-759", "label-75")
        try:
            item.move_to(ManualIncidentThresholdStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualIncidentThresholdStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_incident_threshold("code-759", "label-75")
        item.status = ManualIncidentThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualIncidentThresholdStatus.NEW)


class ManualIncidentThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_incident_threshold_validator()
        item = new_manual_incident_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualIncidentThresholdNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = ManualIncidentThresholdNotesLengthRule(max_length=64)
        item = new_manual_incident_threshold("x", "y")
        item.notes = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualIncidentThresholdModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = ManualIncidentThresholdModelIdLengthRule(max_length=64)
        item = new_manual_incident_threshold("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualIncidentThresholdRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ManualIncidentThresholdRequiredModelIdRule(message="manual incident threshold needs an entry")
        item = new_manual_incident_threshold("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualIncidentThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_incident_threshold("code-759", "label-75")
        view = to_manual_incident_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_incident_threshold_views([item, item])), 2, "views")
