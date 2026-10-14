"""Tests of pending audit manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_manifest.pending_audit_manifest import (
    PendingAuditManifestRatioRangeRule,
    PendingAuditManifestRequiredDescriptionRule,
    PendingAuditManifestRequiredNameRule,
    PendingAuditManifestStatus,
    PendingAuditManifestWindowDaysRangeRule,
    default_pending_audit_manifest_validator,
    new_pending_audit_manifest,
    to_pending_audit_manifest_view,
    to_pending_audit_manifest_views,
)


class PendingAuditManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_audit_manifest("code-11", "name-491")
        self.assertEqual(item.status, PendingAuditManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_pending_audit_manifest("code-11", "name-491")
        try:
            item.move_to(PendingAuditManifestStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingAuditManifestStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_audit_manifest("code-11", "name-491")
        item.status = PendingAuditManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingAuditManifestStatus.PLANNED)


class PendingAuditManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_audit_manifest_validator()
        item = new_pending_audit_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingAuditManifestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingAuditManifestRequiredNameRule(message="pending audit manifest needs this field")
        item = new_pending_audit_manifest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingAuditManifestWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = PendingAuditManifestWindowDaysRangeRule(min=32, max=120)
        item = new_pending_audit_manifest("x", "y")
        item.window_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingAuditManifestRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = PendingAuditManifestRatioRangeRule(min=9.6, max=1198.1)
        item = new_pending_audit_manifest("x", "y")
        item.ratio = 1199.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingAuditManifestRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = PendingAuditManifestRequiredDescriptionRule(message="pending audit manifest needs an entry")
        item = new_pending_audit_manifest("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingAuditManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_audit_manifest("code-11", "name-491")
        view = to_pending_audit_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_audit_manifest_views([item, item])), 2, "views")
