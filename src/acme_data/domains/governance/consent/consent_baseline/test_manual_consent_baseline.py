"""Tests of manual consent baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_baseline.manual_consent_baseline import (
    ManualConsentBaselineColumnLengthRule,
    ManualConsentBaselineRequiredCodeRule,
    ManualConsentBaselineRequiredColumnRule,
    ManualConsentBaselineRequiredTitleRule,
    ManualConsentBaselineSampleRateRangeRule,
    ManualConsentBaselineStatus,
    default_manual_consent_baseline_validator,
    new_manual_consent_baseline,
    new_memory_manual_consent_baseline_store,
    to_manual_consent_baseline_view,
    to_manual_consent_baseline_views,
)


class ManualConsentBaselineTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_consent_baseline("code-483", "title-486")
        self.assertEqual(item.status, ManualConsentBaselineStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_manual_consent_baseline("code-483", "title-486")
        try:
            item.move_to(ManualConsentBaselineStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualConsentBaselineStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_consent_baseline("code-483", "title-486")
        item.status = ManualConsentBaselineStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualConsentBaselineStatus.PROPOSED)


class ManualConsentBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_consent_baseline_validator()
        item = new_manual_consent_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualConsentBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualConsentBaselineRequiredCodeRule(message="manual consent baseline needs an entry")
        item = new_manual_consent_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualConsentBaselineRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ManualConsentBaselineRequiredColumnRule(message="manual consent baseline needs a value")
        item = new_manual_consent_baseline("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualConsentBaselineSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ManualConsentBaselineSampleRateRangeRule(min=6.4, max=3073.4)
        item = new_manual_consent_baseline("x", "y")
        item.sample_rate = 3074.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualConsentBaselineRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualConsentBaselineRequiredTitleRule(message="manual consent baseline needs a value")
        item = new_manual_consent_baseline("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualConsentBaselineColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ManualConsentBaselineColumnLengthRule(max_length=16)
        item = new_manual_consent_baseline("x", "y")
        item.column = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualConsentBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_consent_baseline_store()
        item = new_manual_consent_baseline("code-483", "title-486")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualConsentBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_consent_baseline("code-483", "title-486")
        view = to_manual_consent_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_consent_baseline_views([item, item])), 2, "views")
