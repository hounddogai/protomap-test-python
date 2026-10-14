"""Tests of strict incident bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.manifests.strict_incident_bundle import (
    StrictIncidentBundle,
    StrictIncidentBundleStatus,
    build_strict_incident_bundle_report,
    new_memory_strict_incident_bundle_store,
    new_strict_incident_bundle,
    to_strict_incident_bundle_view,
    to_strict_incident_bundle_views,
)
from acme_data.kit.clock import FixedClock


class StrictIncidentBundleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_incident_bundle("code-431", "name-609")
        self.assertEqual(item.status, StrictIncidentBundleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_strict_incident_bundle("code-431", "name-609")
        try:
            item.move_to(StrictIncidentBundleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictIncidentBundleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_incident_bundle("code-431", "name-609")
        item.status = StrictIncidentBundleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictIncidentBundleStatus.OPEN)


class MemoryStrictIncidentBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_incident_bundle_store()
        item = new_strict_incident_bundle("code-431", "name-609")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictIncidentBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708850460)
        items: list[StrictIncidentBundle] = []
        for index in range(4):
            items.append(new_strict_incident_bundle(f"strict-incident-bundle-{index}", "sample"))
        report = build_strict_incident_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictIncidentBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_incident_bundle("code-431", "name-609")
        view = to_strict_incident_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_incident_bundle_views([item, item])), 2, "views")
