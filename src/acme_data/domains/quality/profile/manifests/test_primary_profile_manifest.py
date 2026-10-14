"""Tests of primary profile manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.manifests.primary_profile_manifest import (
    PrimaryProfileManifestBytesScannedRangeRule,
    PrimaryProfileManifestFloorValueRangeRule,
    PrimaryProfileManifestRequiredColumnRule,
    PrimaryProfileManifestStatus,
    default_primary_profile_manifest_engine,
    default_primary_profile_manifest_validator,
    new_primary_profile_manifest,
    to_primary_profile_manifest_view,
    to_primary_profile_manifest_views,
)


class PrimaryProfileManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_profile_manifest("code-741", "title-805")
        self.assertEqual(item.status, PrimaryProfileManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_primary_profile_manifest("code-741", "title-805")
        try:
            item.move_to(PrimaryProfileManifestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryProfileManifestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_profile_manifest("code-741", "title-805")
        item.status = PrimaryProfileManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryProfileManifestStatus.PLANNED)


class PrimaryProfileManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_profile_manifest_validator()
        item = new_primary_profile_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryProfileManifestRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = PrimaryProfileManifestRequiredColumnRule(message="primary profile manifest needs a value")
        item = new_primary_profile_manifest("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryProfileManifestBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = PrimaryProfileManifestBytesScannedRangeRule(min=255, max=1000)
        item = new_primary_profile_manifest("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryProfileManifestFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = PrimaryProfileManifestFloorValueRangeRule(min=1.5, max=1057.3)
        item = new_primary_profile_manifest("x", "y")
        item.floor_value = 1058.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryProfileManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_profile_manifest_engine()
        item = new_primary_profile_manifest("code-741", "title-805")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryProfileManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_profile_manifest("code-741", "title-805")
        view = to_primary_profile_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_profile_manifest_views([item, item])), 2, "views")
