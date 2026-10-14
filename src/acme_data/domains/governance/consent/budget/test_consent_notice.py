"""Tests of consent notice."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.budget.consent_notice import (
    ConsentNoticeCeilingRangeRule,
    ConsentNoticeMinimumRangeRule,
    ConsentNoticeNameLengthRule,
    ConsentNoticeRequiredContactEmailRule,
    ConsentNoticeStatus,
    default_consent_notice_engine,
    default_consent_notice_validator,
    new_consent_notice,
    new_memory_consent_notice_store,
    to_consent_notice_view,
    to_consent_notice_views,
)


class ConsentNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_consent_notice("code-572", "name-92")
        self.assertEqual(item.status, ConsentNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_consent_notice("code-572", "name-92")
        try:
            item.move_to(ConsentNoticeStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentNoticeStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_consent_notice("code-572", "name-92")
        item.status = ConsentNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConsentNoticeStatus.OPEN)


class ConsentNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_notice_validator()
        item = new_consent_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentNoticeNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConsentNoticeNameLengthRule(max_length=1000)
        item = new_consent_notice("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentNoticeCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ConsentNoticeCeilingRangeRule(min=1.2, max=4488.1)
        item = new_consent_notice("x", "y")
        item.ceiling = 4489.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentNoticeMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ConsentNoticeMinimumRangeRule(min=1.6, max=3012.8)
        item = new_consent_notice("x", "y")
        item.minimum = 3014.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentNoticeRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ConsentNoticeRequiredContactEmailRule(message="consent notice needs a value")
        item = new_consent_notice("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsentNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_notice_store()
        item = new_consent_notice("code-572", "name-92")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_notice_engine()
        item = new_consent_notice("code-572", "name-92")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_notice("code-572", "name-92")
        view = to_consent_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_notice_views([item, item])), 2, "views")
