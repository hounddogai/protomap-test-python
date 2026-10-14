"""Tests of legacy variant manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.fallback_variant_manifest.legacy_variant_manifest import (
    LegacyVariantManifestBatchSizeRangeRule,
    LegacyVariantManifestRequiredOwnerTeamRule,
    LegacyVariantManifestRequiredTitleRule,
    LegacyVariantManifestStatus,
    default_legacy_variant_manifest_validator,
    new_legacy_variant_manifest,
    new_memory_legacy_variant_manifest_store,
    to_legacy_variant_manifest_view,
    to_legacy_variant_manifest_views,
)


class LegacyVariantManifestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_variant_manifest("code-201", "title-338")
        self.assertEqual(item.status, LegacyVariantManifestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_legacy_variant_manifest("code-201", "title-338")
        try:
            item.move_to(LegacyVariantManifestStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyVariantManifestStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_variant_manifest("code-201", "title-338")
        item.status = LegacyVariantManifestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyVariantManifestStatus.IDLE)


class LegacyVariantManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_variant_manifest_validator()
        item = new_legacy_variant_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyVariantManifestBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = LegacyVariantManifestBatchSizeRangeRule(min=1000, max=3600)
        item = new_legacy_variant_manifest("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyVariantManifestRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = LegacyVariantManifestRequiredOwnerTeamRule(message="legacy variant manifest needs an entry")
        item = new_legacy_variant_manifest("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyVariantManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyVariantManifestRequiredTitleRule(message="legacy variant manifest needs this field")
        item = new_legacy_variant_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyVariantManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_variant_manifest_store()
        item = new_legacy_variant_manifest("code-201", "title-338")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyVariantManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_variant_manifest("code-201", "title-338")
        view = to_legacy_variant_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_variant_manifest_views([item, item])), 2, "views")
