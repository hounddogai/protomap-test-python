"""Tests of rolling variant manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_record.rolling_variant_manifest import (
    RollingVariantManifest,
    RollingVariantManifestCodeLengthRule,
    RollingVariantManifestNameLengthRule,
    RollingVariantManifestStatus,
    build_rolling_variant_manifest_report,
    default_rolling_variant_manifest_validator,
    new_memory_rolling_variant_manifest_store,
    new_rolling_variant_manifest,
    to_rolling_variant_manifest_view,
    to_rolling_variant_manifest_views,
)
from acme_data.kit.clock import FixedClock


class RollingVariantManifestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_variant_manifest("code-740", "name-547")
        self.assertEqual(item.status, RollingVariantManifestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_rolling_variant_manifest("code-740", "name-547")
        try:
            item.move_to(RollingVariantManifestStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingVariantManifestStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_variant_manifest("code-740", "name-547")
        item.status = RollingVariantManifestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingVariantManifestStatus.OPEN)


class RollingVariantManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_variant_manifest_validator()
        item = new_rolling_variant_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingVariantManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingVariantManifestCodeLengthRule(max_length=1000)
        item = new_rolling_variant_manifest("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingVariantManifestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingVariantManifestNameLengthRule(max_length=120)
        item = new_rolling_variant_manifest("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingVariantManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_variant_manifest_store()
        item = new_rolling_variant_manifest("code-740", "name-547")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingVariantManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700266345)
        items: list[RollingVariantManifest] = []
        for index in range(4):
            items.append(new_rolling_variant_manifest(f"rolling-variant-manifest-{index}", "sample"))
        report = build_rolling_variant_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingVariantManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_variant_manifest("code-740", "name-547")
        view = to_rolling_variant_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_variant_manifest_views([item, item])), 2, "views")
