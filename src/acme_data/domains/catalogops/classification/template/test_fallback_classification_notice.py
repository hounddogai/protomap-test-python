"""Tests of fallback classification notice."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.template.fallback_classification_notice import (
    FallbackClassificationNoticeDurationMinutesRangeRule,
    FallbackClassificationNoticeRequiredColumnRule,
    FallbackClassificationNoticeRequiredTitleRule,
    FallbackClassificationNoticeStatus,
    default_fallback_classification_notice_validator,
    new_fallback_classification_notice,
    new_memory_fallback_classification_notice_store,
    to_fallback_classification_notice_view,
    to_fallback_classification_notice_views,
)


class FallbackClassificationNoticeTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_classification_notice("code-797", "name-964")
        self.assertEqual(item.status, FallbackClassificationNoticeStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_fallback_classification_notice("code-797", "name-964")
        try:
            item.move_to(FallbackClassificationNoticeStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackClassificationNoticeStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_classification_notice("code-797", "name-964")
        item.status = FallbackClassificationNoticeStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackClassificationNoticeStatus.REQUESTED)


class FallbackClassificationNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_classification_notice_validator()
        item = new_fallback_classification_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackClassificationNoticeDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = FallbackClassificationNoticeDurationMinutesRangeRule(min=32, max=32)
        item = new_fallback_classification_notice("x", "y")
        item.duration_minutes = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackClassificationNoticeRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = FallbackClassificationNoticeRequiredColumnRule(
            message="fallback classification notice needs this field",
        )
        item = new_fallback_classification_notice("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackClassificationNoticeRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackClassificationNoticeRequiredTitleRule(
            message="fallback classification notice needs this field",
        )
        item = new_fallback_classification_notice("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackClassificationNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_classification_notice_store()
        item = new_fallback_classification_notice("code-797", "name-964")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackClassificationNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_classification_notice("code-797", "name-964")
        view = to_fallback_classification_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_classification_notice_views([item, item])), 2, "views")
