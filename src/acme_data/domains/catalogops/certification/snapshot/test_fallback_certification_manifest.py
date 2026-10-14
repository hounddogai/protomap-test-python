"""Tests of fallback certification manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.snapshot.fallback_certification_manifest import (
    FallbackCertificationManifestStatus,
    new_fallback_certification_manifest,
    new_memory_fallback_certification_manifest_store,
    to_fallback_certification_manifest_view,
    to_fallback_certification_manifest_views,
)


class FallbackCertificationManifestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_certification_manifest("code-114", "name-935")
        self.assertEqual(item.status, FallbackCertificationManifestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_fallback_certification_manifest("code-114", "name-935")
        try:
            item.move_to(FallbackCertificationManifestStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackCertificationManifestStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_certification_manifest("code-114", "name-935")
        item.status = FallbackCertificationManifestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackCertificationManifestStatus.NEW)


class MemoryFallbackCertificationManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_certification_manifest_store()
        item = new_fallback_certification_manifest("code-114", "name-935")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackCertificationManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_certification_manifest("code-114", "name-935")
        view = to_fallback_certification_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_certification_manifest_views([item, item])), 2, "views")
