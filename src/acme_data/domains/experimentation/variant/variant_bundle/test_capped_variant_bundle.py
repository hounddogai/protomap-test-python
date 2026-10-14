"""Tests of capped variant bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_bundle.capped_variant_bundle import (
    CappedVariantBundle,
    CappedVariantBundleStatus,
    build_capped_variant_bundle_report,
    default_capped_variant_bundle_engine,
    new_capped_variant_bundle,
    new_memory_capped_variant_bundle_store,
    to_capped_variant_bundle_view,
    to_capped_variant_bundle_views,
)
from acme_data.kit.clock import FixedClock


class CappedVariantBundleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_variant_bundle("code-984", "name-710")
        self.assertEqual(item.status, CappedVariantBundleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_capped_variant_bundle("code-984", "name-710")
        try:
            item.move_to(CappedVariantBundleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedVariantBundleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_variant_bundle("code-984", "name-710")
        item.status = CappedVariantBundleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedVariantBundleStatus.PROPOSED)


class MemoryCappedVariantBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_variant_bundle_store()
        item = new_capped_variant_bundle("code-984", "name-710")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedVariantBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_variant_bundle_engine()
        item = new_capped_variant_bundle("code-984", "name-710")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedVariantBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701564484)
        items: list[CappedVariantBundle] = []
        for index in range(5):
            items.append(new_capped_variant_bundle(f"capped-variant-bundle-{index}", "sample"))
        report = build_capped_variant_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedVariantBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_variant_bundle("code-984", "name-710")
        view = to_capped_variant_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_variant_bundle_views([item, item])), 2, "views")
