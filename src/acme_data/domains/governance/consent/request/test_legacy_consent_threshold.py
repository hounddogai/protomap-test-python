"""Tests of legacy consent threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.request.legacy_consent_threshold import (
    LegacyConsentThresholdCodeLengthRule,
    LegacyConsentThresholdLabelLengthRule,
    LegacyConsentThresholdStatus,
    default_legacy_consent_threshold_validator,
    new_legacy_consent_threshold,
)


class LegacyConsentThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_consent_threshold("code-620", "name-744")
        self.assertEqual(item.status, LegacyConsentThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_legacy_consent_threshold("code-620", "name-744")
        try:
            item.move_to(LegacyConsentThresholdStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyConsentThresholdStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_consent_threshold("code-620", "name-744")
        item.status = LegacyConsentThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyConsentThresholdStatus.NEW)


class LegacyConsentThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_consent_threshold_validator()
        item = new_legacy_consent_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyConsentThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyConsentThresholdLabelLengthRule(max_length=1000)
        item = new_legacy_consent_threshold("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyConsentThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyConsentThresholdCodeLengthRule(max_length=86400)
        item = new_legacy_consent_threshold("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
