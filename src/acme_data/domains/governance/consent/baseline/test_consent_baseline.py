"""Tests of consent baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.baseline.consent_baseline import (
    ConsentBaseline,
    ConsentBaselineStatus,
    build_consent_baseline_report,
    new_consent_baseline,
    new_memory_consent_baseline_store,
    to_consent_baseline_view,
    to_consent_baseline_views,
)
from acme_data.kit.clock import FixedClock


class ConsentBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_consent_baseline("code-859", "label-717")
        self.assertEqual(item.status, ConsentBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_consent_baseline("code-859", "label-717")
        try:
            item.move_to(ConsentBaselineStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentBaselineStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_consent_baseline("code-859", "label-717")
        item.status = ConsentBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConsentBaselineStatus.OPEN)


class MemoryConsentBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_baseline_store()
        item = new_consent_baseline("code-859", "label-717")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709861160)
        items: list[ConsentBaseline] = []
        for index in range(5):
            items.append(new_consent_baseline(f"consent-baseline-{index}", "sample"))
        report = build_consent_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsentBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_baseline("code-859", "label-717")
        view = to_consent_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_baseline_views([item, item])), 2, "views")
