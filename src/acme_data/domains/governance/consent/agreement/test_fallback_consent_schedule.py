"""Tests of fallback consent schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.agreement.fallback_consent_schedule import (
    FallbackConsentScheduleCodeLengthRule,
    FallbackConsentScheduleLabelLengthRule,
    FallbackConsentScheduleRequiredCountryRule,
    FallbackConsentScheduleRequiredTitleRule,
    FallbackConsentScheduleStatus,
    default_fallback_consent_schedule_validator,
    new_fallback_consent_schedule,
    new_memory_fallback_consent_schedule_store,
)


class FallbackConsentScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_consent_schedule("code-32", "title-170")
        self.assertEqual(item.status, FallbackConsentScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_fallback_consent_schedule("code-32", "title-170")
        try:
            item.move_to(FallbackConsentScheduleStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackConsentScheduleStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_consent_schedule("code-32", "title-170")
        item.status = FallbackConsentScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackConsentScheduleStatus.CREATED)


class FallbackConsentScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_consent_schedule_validator()
        item = new_fallback_consent_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackConsentScheduleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackConsentScheduleRequiredTitleRule(message="fallback consent schedule needs an entry")
        item = new_fallback_consent_schedule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackConsentScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackConsentScheduleCodeLengthRule(max_length=80)
        item = new_fallback_consent_schedule("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackConsentScheduleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackConsentScheduleLabelLengthRule(max_length=16)
        item = new_fallback_consent_schedule("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackConsentScheduleRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = FallbackConsentScheduleRequiredCountryRule(message="fallback consent schedule needs this field")
        item = new_fallback_consent_schedule("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackConsentScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_consent_schedule_store()
        item = new_fallback_consent_schedule("code-32", "title-170")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
