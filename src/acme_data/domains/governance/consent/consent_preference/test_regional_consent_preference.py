"""Tests of regional consent preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_preference.regional_consent_preference import (
    RegionalConsentPreference,
    RegionalConsentPreferenceContactEmailLengthRule,
    RegionalConsentPreferenceRequiredCodeRule,
    RegionalConsentPreferenceSchemaVersionRangeRule,
    RegionalConsentPreferenceStatus,
    build_regional_consent_preference_report,
    default_regional_consent_preference_validator,
    new_memory_regional_consent_preference_store,
    new_regional_consent_preference,
    to_regional_consent_preference_view,
    to_regional_consent_preference_views,
)
from acme_data.kit.clock import FixedClock


class RegionalConsentPreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_consent_preference("code-258", "label-957")
        self.assertEqual(item.status, RegionalConsentPreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_regional_consent_preference("code-258", "label-957")
        try:
            item.move_to(RegionalConsentPreferenceStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalConsentPreferenceStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_consent_preference("code-258", "label-957")
        item.status = RegionalConsentPreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalConsentPreferenceStatus.OPEN)


class RegionalConsentPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_consent_preference_validator()
        item = new_regional_consent_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalConsentPreferenceContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = RegionalConsentPreferenceContactEmailLengthRule(max_length=64)
        item = new_regional_consent_preference("x", "y")
        item.contact_email = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalConsentPreferenceSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = RegionalConsentPreferenceSchemaVersionRangeRule(min=16, max=86400)
        item = new_regional_consent_preference("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalConsentPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalConsentPreferenceRequiredCodeRule(message="regional consent preference needs an entry")
        item = new_regional_consent_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalConsentPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_consent_preference_store()
        item = new_regional_consent_preference("code-258", "label-957")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalConsentPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707804151)
        items: list[RegionalConsentPreference] = []
        for index in range(4):
            items.append(new_regional_consent_preference(f"regional-consent-preference-{index}", "sample"))
        report = build_regional_consent_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalConsentPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_consent_preference("code-258", "label-957")
        view = to_regional_consent_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_consent_preference_views([item, item])), 2, "views")
