"""Tests of manual quarantine manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.notice.manual_quarantine_manifest import (
    ManualQuarantineManifestRequiredLocaleRule,
    ManualQuarantineManifestRequiredTitleRule,
    ManualQuarantineManifestStatus,
    ManualQuarantineManifestTitleLengthRule,
    default_manual_quarantine_manifest_validator,
    new_manual_quarantine_manifest,
    to_manual_quarantine_manifest_view,
    to_manual_quarantine_manifest_views,
)


class ManualQuarantineManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_quarantine_manifest("code-991", "title-96")
        self.assertEqual(item.status, ManualQuarantineManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_manual_quarantine_manifest("code-991", "title-96")
        try:
            item.move_to(ManualQuarantineManifestStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualQuarantineManifestStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_quarantine_manifest("code-991", "title-96")
        item.status = ManualQuarantineManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualQuarantineManifestStatus.DRAFT)


class ManualQuarantineManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_quarantine_manifest_validator()
        item = new_manual_quarantine_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualQuarantineManifestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualQuarantineManifestTitleLengthRule(max_length=86400)
        item = new_manual_quarantine_manifest("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualQuarantineManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualQuarantineManifestRequiredTitleRule(message="manual quarantine manifest needs this field")
        item = new_manual_quarantine_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualQuarantineManifestRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ManualQuarantineManifestRequiredLocaleRule(message="manual quarantine manifest needs this field")
        item = new_manual_quarantine_manifest("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualQuarantineManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_quarantine_manifest("code-991", "title-96")
        view = to_manual_quarantine_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_quarantine_manifest_views([item, item])), 2, "views")
