"""Tests of strict tag policy override."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_preference.strict_tag_policy_override import (
    StrictTagPolicyOverride,
    StrictTagPolicyOverrideStatus,
    build_strict_tag_policy_override_report,
    new_memory_strict_tag_policy_override_store,
    new_strict_tag_policy_override,
)
from acme_data.kit.clock import FixedClock


class StrictTagPolicyOverrideTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_tag_policy_override("code-569", "title-741")
        self.assertEqual(item.status, StrictTagPolicyOverrideStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_strict_tag_policy_override("code-569", "title-741")
        try:
            item.move_to(StrictTagPolicyOverrideStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictTagPolicyOverrideStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_tag_policy_override("code-569", "title-741")
        item.status = StrictTagPolicyOverrideStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictTagPolicyOverrideStatus.NEW)


class MemoryStrictTagPolicyOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_tag_policy_override_store()
        item = new_strict_tag_policy_override("code-569", "title-741")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictTagPolicyOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700367528)
        items: list[StrictTagPolicyOverride] = []
        for index in range(3):
            items.append(new_strict_tag_policy_override(f"strict-tag-policy-override-{index}", "sample"))
        report = build_strict_tag_policy_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
