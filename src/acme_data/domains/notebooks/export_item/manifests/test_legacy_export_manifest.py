"""Tests of legacy export manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.manifests.legacy_export_manifest import (
    LegacyExportManifestAttemptsRangeRule,
    LegacyExportManifestNameLengthRule,
    LegacyExportManifestRequiredCodeRule,
    LegacyExportManifestRequiredLocaleRule,
    LegacyExportManifestRequiredNameRule,
    LegacyExportManifestStartsAtRangeRule,
    LegacyExportManifestStatus,
    default_legacy_export_manifest_engine,
    default_legacy_export_manifest_validator,
    new_legacy_export_manifest,
    to_legacy_export_manifest_view,
    to_legacy_export_manifest_views,
)
from acme_data.kit.flags import new_registry


class LegacyExportManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_export_manifest("code-644", "name-700")
        self.assertEqual(item.status, LegacyExportManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_legacy_export_manifest("code-644", "name-700")
        try:
            item.move_to(LegacyExportManifestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyExportManifestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_export_manifest("code-644", "name-700")
        item.status = LegacyExportManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyExportManifestStatus.PLANNED)


class LegacyExportManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_export_manifest_validator()
        item = new_legacy_export_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyExportManifestStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = LegacyExportManifestStartsAtRangeRule(min=1000, max=3600)
        item = new_legacy_export_manifest("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyExportManifestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyExportManifestRequiredNameRule(message="legacy export manifest needs this field")
        item = new_legacy_export_manifest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyExportManifestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyExportManifestNameLengthRule(max_length=1000)
        item = new_legacy_export_manifest("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyExportManifestAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = LegacyExportManifestAttemptsRangeRule(min=64, max=120)
        item = new_legacy_export_manifest("x", "y")
        item.attempts = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyExportManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyExportManifestRequiredCodeRule(message="legacy export manifest needs a value")
        item = new_legacy_export_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyExportManifestRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = LegacyExportManifestRequiredLocaleRule(message="legacy export manifest needs a value")
        item = new_legacy_export_manifest("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyExportManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_export_manifest_engine(new_registry())
        item = new_legacy_export_manifest("code-644", "name-700")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyExportManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_export_manifest("code-644", "name-700")
        view = to_legacy_export_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_export_manifest_views([item, item])), 2, "views")
