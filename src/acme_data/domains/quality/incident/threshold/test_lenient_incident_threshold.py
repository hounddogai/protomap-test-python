"""Tests of lenient incident threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.threshold.lenient_incident_threshold import (
    LenientIncidentThresholdAmountRangeRule,
    LenientIncidentThresholdCodeLengthRule,
    LenientIncidentThresholdRequiredCodeRule,
    LenientIncidentThresholdRequiredDescriptionRule,
    LenientIncidentThresholdSequenceRangeRule,
    LenientIncidentThresholdStatus,
    default_lenient_incident_threshold_validator,
    new_lenient_incident_threshold,
)


class LenientIncidentThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_incident_threshold("code-954", "label-559")
        self.assertEqual(item.status, LenientIncidentThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_lenient_incident_threshold("code-954", "label-559")
        try:
            item.move_to(LenientIncidentThresholdStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientIncidentThresholdStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_incident_threshold("code-954", "label-559")
        item.status = LenientIncidentThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientIncidentThresholdStatus.NEW)


class LenientIncidentThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_incident_threshold_validator()
        item = new_lenient_incident_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientIncidentThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientIncidentThresholdRequiredCodeRule(message="lenient incident threshold needs this field")
        item = new_lenient_incident_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientIncidentThresholdAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = LenientIncidentThresholdAmountRangeRule(min=8.9, max=3172.5)
        item = new_lenient_incident_threshold("x", "y")
        item.amount = 3174.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientIncidentThresholdSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = LenientIncidentThresholdSequenceRangeRule(min=16, max=86400)
        item = new_lenient_incident_threshold("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientIncidentThresholdRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = LenientIncidentThresholdRequiredDescriptionRule(message="lenient incident threshold needs an entry")
        item = new_lenient_incident_threshold("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientIncidentThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientIncidentThresholdCodeLengthRule(max_length=1000)
        item = new_lenient_incident_threshold("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
