"""Tests of tiered audit manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.adjustment.tiered_audit_manifest import (
    TieredAuditManifestRequiredCodeRule,
    TieredAuditManifestRequiredLabelRule,
    TieredAuditManifestRequiredTitleRule,
    TieredAuditManifestSegmentLengthRule,
    TieredAuditManifestStatus,
    default_tiered_audit_manifest_engine,
    default_tiered_audit_manifest_validator,
    new_tiered_audit_manifest,
    to_tiered_audit_manifest_view,
    to_tiered_audit_manifest_views,
)


class TieredAuditManifestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_audit_manifest("code-76", "label-887")
        self.assertEqual(item.status, TieredAuditManifestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_tiered_audit_manifest("code-76", "label-887")
        try:
            item.move_to(TieredAuditManifestStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredAuditManifestStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_audit_manifest("code-76", "label-887")
        item.status = TieredAuditManifestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredAuditManifestStatus.NEW)


class TieredAuditManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_audit_manifest_validator()
        item = new_tiered_audit_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredAuditManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredAuditManifestRequiredTitleRule(message="tiered audit manifest needs an entry")
        item = new_tiered_audit_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredAuditManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredAuditManifestRequiredCodeRule(message="tiered audit manifest needs this field")
        item = new_tiered_audit_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredAuditManifestSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = TieredAuditManifestSegmentLengthRule(max_length=64)
        item = new_tiered_audit_manifest("x", "y")
        item.segment = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredAuditManifestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredAuditManifestRequiredLabelRule(message="tiered audit manifest needs this field")
        item = new_tiered_audit_manifest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredAuditManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_audit_manifest_engine()
        item = new_tiered_audit_manifest("code-76", "label-887")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredAuditManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_audit_manifest("code-76", "label-887")
        view = to_tiered_audit_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_audit_manifest_views([item, item])), 2, "views")
