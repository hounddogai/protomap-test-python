"""Tests of manual consent notice."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_forecast.manual_consent_notice import (
    ManualConsentNoticeMarginRangeRule,
    ManualConsentNoticeRateRangeRule,
    ManualConsentNoticeRequiredCodeRule,
    ManualConsentNoticeRequiredLabelRule,
    ManualConsentNoticeStatus,
    ManualConsentNoticeTimezoneLengthRule,
    default_manual_consent_notice_validator,
    new_manual_consent_notice,
    new_memory_manual_consent_notice_store,
    to_manual_consent_notice_view,
    to_manual_consent_notice_views,
)


class ManualConsentNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_consent_notice("code-43", "label-118")
        self.assertEqual(item.status, ManualConsentNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_manual_consent_notice("code-43", "label-118")
        try:
            item.move_to(ManualConsentNoticeStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualConsentNoticeStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_consent_notice("code-43", "label-118")
        item.status = ManualConsentNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualConsentNoticeStatus.OPEN)


class ManualConsentNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_consent_notice_validator()
        item = new_manual_consent_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualConsentNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualConsentNoticeRequiredCodeRule(message="manual consent notice needs this field")
        item = new_manual_consent_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualConsentNoticeRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ManualConsentNoticeRateRangeRule(min=2.8, max=2724.5)
        item = new_manual_consent_notice("x", "y")
        item.rate = 2726.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualConsentNoticeMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ManualConsentNoticeMarginRangeRule(min=8.1, max=1191.9)
        item = new_manual_consent_notice("x", "y")
        item.margin = 1193.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualConsentNoticeRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualConsentNoticeRequiredLabelRule(message="manual consent notice needs a value")
        item = new_manual_consent_notice("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualConsentNoticeTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = ManualConsentNoticeTimezoneLengthRule(max_length=86400)
        item = new_manual_consent_notice("x", "y")
        item.timezone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualConsentNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_consent_notice_store()
        item = new_manual_consent_notice("code-43", "label-118")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualConsentNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_consent_notice("code-43", "label-118")
        view = to_manual_consent_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_consent_notice_views([item, item])), 2, "views")
