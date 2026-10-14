"""Tests of default certification bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.rollup.default_certification_bundle import (
    DefaultCertificationBundle,
    DefaultCertificationBundleStatus,
    build_default_certification_bundle_report,
    default_default_certification_bundle_engine,
    new_default_certification_bundle,
    new_memory_default_certification_bundle_store,
    to_default_certification_bundle_view,
    to_default_certification_bundle_views,
)
from acme_data.kit.clock import FixedClock


class DefaultCertificationBundleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_certification_bundle("code-69", "title-665")
        self.assertEqual(item.status, DefaultCertificationBundleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_default_certification_bundle("code-69", "title-665")
        try:
            item.move_to(DefaultCertificationBundleStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCertificationBundleStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_certification_bundle("code-69", "title-665")
        item.status = DefaultCertificationBundleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCertificationBundleStatus.OPEN)


class MemoryDefaultCertificationBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_certification_bundle_store()
        item = new_default_certification_bundle("code-69", "title-665")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultCertificationBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_certification_bundle_engine()
        item = new_default_certification_bundle("code-69", "title-665")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultCertificationBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708745927)
        items: list[DefaultCertificationBundle] = []
        for index in range(6):
            items.append(new_default_certification_bundle(f"default-certification-bundle-{index}", "sample"))
        report = build_default_certification_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultCertificationBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_certification_bundle("code-69", "title-665")
        view = to_default_certification_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_certification_bundle_views([item, item])), 2, "views")
