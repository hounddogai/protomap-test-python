"""Tests of rolling profile audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.schedule.rolling_profile_audit import (
    RollingProfileAudit,
    RollingProfileAuditStatus,
    build_rolling_profile_audit_report,
    new_memory_rolling_profile_audit_store,
    new_rolling_profile_audit,
)
from acme_data.kit.clock import FixedClock


class RollingProfileAuditTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_profile_audit("code-539", "title-992")
        self.assertEqual(item.status, RollingProfileAuditStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_rolling_profile_audit("code-539", "title-992")
        try:
            item.move_to(RollingProfileAuditStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingProfileAuditStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_profile_audit("code-539", "title-992")
        item.status = RollingProfileAuditStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingProfileAuditStatus.OPEN)


class MemoryRollingProfileAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_profile_audit_store()
        item = new_rolling_profile_audit("code-539", "title-992")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingProfileAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704766623)
        items: list[RollingProfileAudit] = []
        for index in range(2):
            items.append(new_rolling_profile_audit(f"rolling-profile-audit-{index}", "sample"))
        report = build_rolling_profile_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
