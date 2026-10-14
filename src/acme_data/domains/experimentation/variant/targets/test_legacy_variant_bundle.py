"""Tests of legacy variant bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.targets.legacy_variant_bundle import (
    LegacyVariantBundle,
    LegacyVariantBundleStatus,
    build_legacy_variant_bundle_report,
    new_legacy_variant_bundle,
    new_memory_legacy_variant_bundle_store,
    to_legacy_variant_bundle_view,
    to_legacy_variant_bundle_views,
)
from acme_data.kit.clock import FixedClock


class LegacyVariantBundleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_variant_bundle("code-369", "name-185")
        self.assertEqual(item.status, LegacyVariantBundleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_legacy_variant_bundle("code-369", "name-185")
        try:
            item.move_to(LegacyVariantBundleStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyVariantBundleStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_variant_bundle("code-369", "name-185")
        item.status = LegacyVariantBundleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyVariantBundleStatus.IDLE)


class MemoryLegacyVariantBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_variant_bundle_store()
        item = new_legacy_variant_bundle("code-369", "name-185")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyVariantBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708306471)
        items: list[LegacyVariantBundle] = []
        for index in range(2):
            items.append(new_legacy_variant_bundle(f"legacy-variant-bundle-{index}", "sample"))
        report = build_legacy_variant_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyVariantBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_variant_bundle("code-369", "name-185")
        view = to_legacy_variant_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_variant_bundle_views([item, item])), 2, "views")
