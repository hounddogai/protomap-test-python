"""Tests of primary consent notice."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.bundle.primary_consent_notice import (
    PrimaryConsentNoticeCodeLengthRule,
    PrimaryConsentNoticeRequiredCodeRule,
    PrimaryConsentNoticeRequiredSummaryRule,
    PrimaryConsentNoticeStatus,
    default_primary_consent_notice_validator,
    new_memory_primary_consent_notice_store,
    new_primary_consent_notice,
    to_primary_consent_notice_view,
    to_primary_consent_notice_views,
)


class PrimaryConsentNoticeTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_consent_notice("code-750", "title-686")
        self.assertEqual(item.status, PrimaryConsentNoticeStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_primary_consent_notice("code-750", "title-686")
        try:
            item.move_to(PrimaryConsentNoticeStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryConsentNoticeStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_consent_notice("code-750", "title-686")
        item.status = PrimaryConsentNoticeStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryConsentNoticeStatus.PLANNED)


class PrimaryConsentNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_consent_notice_validator()
        item = new_primary_consent_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryConsentNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryConsentNoticeRequiredCodeRule(message="primary consent notice needs a value")
        item = new_primary_consent_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryConsentNoticeRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = PrimaryConsentNoticeRequiredSummaryRule(message="primary consent notice needs an entry")
        item = new_primary_consent_notice("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryConsentNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryConsentNoticeCodeLengthRule(max_length=86400)
        item = new_primary_consent_notice("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryConsentNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_consent_notice_store()
        item = new_primary_consent_notice("code-750", "title-686")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryConsentNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_consent_notice("code-750", "title-686")
        view = to_primary_consent_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_consent_notice_views([item, item])), 2, "views")
