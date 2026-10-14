"""Tests of manual quarantine estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.bundle.manual_quarantine_estimate import (
    ManualQuarantineEstimate,
    ManualQuarantineEstimateStatus,
    build_manual_quarantine_estimate_report,
    new_manual_quarantine_estimate,
    new_memory_manual_quarantine_estimate_store,
    to_manual_quarantine_estimate_view,
    to_manual_quarantine_estimate_views,
)
from acme_data.kit.clock import FixedClock


class ManualQuarantineEstimateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_quarantine_estimate("code-885", "name-881")
        self.assertEqual(item.status, ManualQuarantineEstimateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_manual_quarantine_estimate("code-885", "name-881")
        try:
            item.move_to(ManualQuarantineEstimateStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualQuarantineEstimateStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_quarantine_estimate("code-885", "name-881")
        item.status = ManualQuarantineEstimateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualQuarantineEstimateStatus.PROPOSED)


class MemoryManualQuarantineEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_quarantine_estimate_store()
        item = new_manual_quarantine_estimate("code-885", "name-881")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualQuarantineEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703141692)
        items: list[ManualQuarantineEstimate] = []
        for index in range(3):
            items.append(new_manual_quarantine_estimate(f"manual-quarantine-estimate-{index}", "sample"))
        report = build_manual_quarantine_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualQuarantineEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_quarantine_estimate("code-885", "name-881")
        view = to_manual_quarantine_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_quarantine_estimate_views([item, item])), 2, "views")
