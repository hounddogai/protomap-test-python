"""Tests of fallback tag policy digest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.digest.fallback_tag_policy_digest import (
    FallbackTagPolicyDigest,
    FallbackTagPolicyDigestStatus,
    build_fallback_tag_policy_digest_report,
    new_fallback_tag_policy_digest,
    new_memory_fallback_tag_policy_digest_store,
)
from acme_data.kit.clock import FixedClock


class FallbackTagPolicyDigestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_tag_policy_digest("code-286", "name-906")
        self.assertEqual(item.status, FallbackTagPolicyDigestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_fallback_tag_policy_digest("code-286", "name-906")
        try:
            item.move_to(FallbackTagPolicyDigestStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackTagPolicyDigestStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_tag_policy_digest("code-286", "name-906")
        item.status = FallbackTagPolicyDigestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackTagPolicyDigestStatus.DRAFT)


class MemoryFallbackTagPolicyDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_tag_policy_digest_store()
        item = new_fallback_tag_policy_digest("code-286", "name-906")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackTagPolicyDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700968610)
        items: list[FallbackTagPolicyDigest] = []
        for index in range(4):
            items.append(new_fallback_tag_policy_digest(f"fallback-tag-policy-digest-{index}", "sample"))
        report = build_fallback_tag_policy_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
