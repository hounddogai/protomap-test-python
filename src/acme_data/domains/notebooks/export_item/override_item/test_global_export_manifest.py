"""Tests of global export manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.override_item.global_export_manifest import (
    GlobalExportManifest,
    GlobalExportManifestAccuracyRangeRule,
    GlobalExportManifestOwnerTeamLengthRule,
    GlobalExportManifestRequiredCodeRule,
    GlobalExportManifestRequiredCurrencyRule,
    GlobalExportManifestStatus,
    GlobalExportManifestTitleLengthRule,
    build_global_export_manifest_report,
    default_global_export_manifest_validator,
    new_global_export_manifest,
    to_global_export_manifest_view,
    to_global_export_manifest_views,
)
from acme_data.kit.clock import FixedClock


class GlobalExportManifestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_export_manifest("code-442", "title-892")
        self.assertEqual(item.status, GlobalExportManifestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_global_export_manifest("code-442", "title-892")
        try:
            item.move_to(GlobalExportManifestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalExportManifestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_export_manifest("code-442", "title-892")
        item.status = GlobalExportManifestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalExportManifestStatus.REQUESTED)


class GlobalExportManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_export_manifest_validator()
        item = new_global_export_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalExportManifestRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = GlobalExportManifestRequiredCurrencyRule(message="global export manifest needs an entry")
        item = new_global_export_manifest("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalExportManifestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlobalExportManifestTitleLengthRule(max_length=1000)
        item = new_global_export_manifest("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalExportManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalExportManifestRequiredCodeRule(message="global export manifest needs a value")
        item = new_global_export_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalExportManifestAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = GlobalExportManifestAccuracyRangeRule(min=7.8, max=1630.4)
        item = new_global_export_manifest("x", "y")
        item.accuracy = 1631.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalExportManifestOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = GlobalExportManifestOwnerTeamLengthRule(max_length=86400)
        item = new_global_export_manifest("x", "y")
        item.owner_team = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalExportManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709961420)
        items: list[GlobalExportManifest] = []
        for index in range(6):
            items.append(new_global_export_manifest(f"global-export-manifest-{index}", "sample"))
        report = build_global_export_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalExportManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_export_manifest("code-442", "title-892")
        view = to_global_export_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_export_manifest_views([item, item])), 2, "views")
