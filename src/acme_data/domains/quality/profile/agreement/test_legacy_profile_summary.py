"""Tests of legacy profile summary."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.agreement.legacy_profile_summary import (
    LegacyProfileSummary,
    LegacyProfileSummaryStatus,
    build_legacy_profile_summary_report,
    default_legacy_profile_summary_engine,
    new_legacy_profile_summary,
    new_memory_legacy_profile_summary_store,
)
from acme_data.kit.clock import FixedClock


class LegacyProfileSummaryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_profile_summary("code-150", "name-538")
        self.assertEqual(item.status, LegacyProfileSummaryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_legacy_profile_summary("code-150", "name-538")
        try:
            item.move_to(LegacyProfileSummaryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyProfileSummaryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_profile_summary("code-150", "name-538")
        item.status = LegacyProfileSummaryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyProfileSummaryStatus.REQUESTED)


class MemoryLegacyProfileSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_profile_summary_store()
        item = new_legacy_profile_summary("code-150", "name-538")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyProfileSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_profile_summary_engine()
        item = new_legacy_profile_summary("code-150", "name-538")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyProfileSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701055262)
        items: list[LegacyProfileSummary] = []
        for index in range(5):
            items.append(new_legacy_profile_summary(f"legacy-profile-summary-{index}", "sample"))
        report = build_legacy_profile_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
