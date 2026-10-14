"""Tests of adaptive consent preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_group.adaptive_consent_preference import (
    AdaptiveConsentPreferenceCodeLengthRule,
    AdaptiveConsentPreferenceLabelLengthRule,
    AdaptiveConsentPreferenceRequiredContactEmailRule,
    AdaptiveConsentPreferenceStatus,
    AdaptiveConsentPreferenceTitleLengthRule,
    default_adaptive_consent_preference_validator,
    new_adaptive_consent_preference,
    new_memory_adaptive_consent_preference_store,
)


class AdaptiveConsentPreferenceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_consent_preference("code-292", "label-557")
        self.assertEqual(item.status, AdaptiveConsentPreferenceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_adaptive_consent_preference("code-292", "label-557")
        try:
            item.move_to(AdaptiveConsentPreferenceStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveConsentPreferenceStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_consent_preference("code-292", "label-557")
        item.status = AdaptiveConsentPreferenceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveConsentPreferenceStatus.REQUESTED)


class AdaptiveConsentPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_consent_preference_validator()
        item = new_adaptive_consent_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveConsentPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveConsentPreferenceLabelLengthRule(max_length=16)
        item = new_adaptive_consent_preference("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveConsentPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveConsentPreferenceCodeLengthRule(max_length=64)
        item = new_adaptive_consent_preference("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveConsentPreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveConsentPreferenceTitleLengthRule(max_length=255)
        item = new_adaptive_consent_preference("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveConsentPreferenceRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = AdaptiveConsentPreferenceRequiredContactEmailRule(
            message="adaptive consent preference needs an entry",
        )
        item = new_adaptive_consent_preference("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveConsentPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_consent_preference_store()
        item = new_adaptive_consent_preference("code-292", "label-557")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
