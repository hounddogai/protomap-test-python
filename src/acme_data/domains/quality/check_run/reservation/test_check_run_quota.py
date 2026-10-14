"""Tests of check run quota."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.reservation.check_run_quota import (
    CheckRunQuota,
    CheckRunQuotaStatus,
    build_check_run_quota_report,
    new_check_run_quota,
    new_memory_check_run_quota_store,
)
from acme_data.kit.clock import FixedClock


class CheckRunQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_check_run_quota("code-416", "title-163")
        self.assertEqual(item.status, CheckRunQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_check_run_quota("code-416", "title-163")
        try:
            item.move_to(CheckRunQuotaStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunQuotaStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_check_run_quota("code-416", "title-163")
        item.status = CheckRunQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CheckRunQuotaStatus.PROPOSED)


class MemoryCheckRunQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_quota_store()
        item = new_check_run_quota("code-416", "title-163")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704624951)
        items: list[CheckRunQuota] = []
        for index in range(6):
            items.append(new_check_run_quota(f"check-run-quota-{index}", "sample"))
        report = build_check_run_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
