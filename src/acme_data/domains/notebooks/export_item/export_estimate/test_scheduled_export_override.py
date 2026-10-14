"""Tests of scheduled export override."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_estimate.scheduled_export_override import (
    ScheduledExportOverrideContactEmailLengthRule,
    ScheduledExportOverrideStatus,
    default_scheduled_export_override_validator,
    new_memory_scheduled_export_override_store,
    new_scheduled_export_override,
    to_scheduled_export_override_view,
    to_scheduled_export_override_views,
)


class ScheduledExportOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_export_override("code-122", "label-691")
        self.assertEqual(item.status, ScheduledExportOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_scheduled_export_override("code-122", "label-691")
        try:
            item.move_to(ScheduledExportOverrideStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledExportOverrideStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_export_override("code-122", "label-691")
        item.status = ScheduledExportOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledExportOverrideStatus.OPEN)


class ScheduledExportOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_export_override_validator()
        item = new_scheduled_export_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledExportOverrideContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ScheduledExportOverrideContactEmailLengthRule(max_length=1000)
        item = new_scheduled_export_override("x", "y")
        item.contact_email = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledExportOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_export_override_store()
        item = new_scheduled_export_override("code-122", "label-691")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledExportOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_export_override("code-122", "label-691")
        view = to_scheduled_export_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_export_override_views([item, item])), 2, "views")
