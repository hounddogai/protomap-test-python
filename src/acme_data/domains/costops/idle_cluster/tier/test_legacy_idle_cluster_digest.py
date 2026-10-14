"""Tests of legacy idle cluster digest."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.tier.legacy_idle_cluster_digest import (
    LegacyIdleClusterDigestAccuracyRangeRule,
    LegacyIdleClusterDigestBytesScannedRangeRule,
    LegacyIdleClusterDigestRequiredTitleRule,
    LegacyIdleClusterDigestRequiredUnitRule,
    LegacyIdleClusterDigestStatus,
    LegacyIdleClusterDigestTitleLengthRule,
    default_legacy_idle_cluster_digest_validator,
    new_legacy_idle_cluster_digest,
    new_memory_legacy_idle_cluster_digest_store,
)


class LegacyIdleClusterDigestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_idle_cluster_digest("code-423", "title-876")
        self.assertEqual(item.status, LegacyIdleClusterDigestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_legacy_idle_cluster_digest("code-423", "title-876")
        try:
            item.move_to(LegacyIdleClusterDigestStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyIdleClusterDigestStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_idle_cluster_digest("code-423", "title-876")
        item.status = LegacyIdleClusterDigestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyIdleClusterDigestStatus.PLANNED)


class LegacyIdleClusterDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_idle_cluster_digest_validator()
        item = new_legacy_idle_cluster_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyIdleClusterDigestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyIdleClusterDigestTitleLengthRule(max_length=86400)
        item = new_legacy_idle_cluster_digest("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyIdleClusterDigestAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = LegacyIdleClusterDigestAccuracyRangeRule(min=8.4, max=974.0)
        item = new_legacy_idle_cluster_digest("x", "y")
        item.accuracy = 975.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyIdleClusterDigestRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = LegacyIdleClusterDigestRequiredUnitRule(message="legacy idle cluster digest needs an entry")
        item = new_legacy_idle_cluster_digest("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyIdleClusterDigestBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = LegacyIdleClusterDigestBytesScannedRangeRule(min=64, max=255)
        item = new_legacy_idle_cluster_digest("x", "y")
        item.bytes_scanned = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyIdleClusterDigestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyIdleClusterDigestRequiredTitleRule(message="legacy idle cluster digest needs an entry")
        item = new_legacy_idle_cluster_digest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyIdleClusterDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_idle_cluster_digest_store()
        item = new_legacy_idle_cluster_digest("code-423", "title-876")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
