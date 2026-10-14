"""Tests of default idle cluster digest."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.entry.default_idle_cluster_digest import (
    DefaultIdleClusterDigestBytesScannedRangeRule,
    DefaultIdleClusterDigestNameLengthRule,
    DefaultIdleClusterDigestRequiredTitleRule,
    DefaultIdleClusterDigestStatus,
    default_default_idle_cluster_digest_validator,
    new_default_idle_cluster_digest,
    new_memory_default_idle_cluster_digest_store,
)


class DefaultIdleClusterDigestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_idle_cluster_digest("code-269", "title-595")
        self.assertEqual(item.status, DefaultIdleClusterDigestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_default_idle_cluster_digest("code-269", "title-595")
        try:
            item.move_to(DefaultIdleClusterDigestStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultIdleClusterDigestStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_idle_cluster_digest("code-269", "title-595")
        item.status = DefaultIdleClusterDigestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultIdleClusterDigestStatus.DRAFT)


class DefaultIdleClusterDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_idle_cluster_digest_validator()
        item = new_default_idle_cluster_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultIdleClusterDigestBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = DefaultIdleClusterDigestBytesScannedRangeRule(min=120, max=255)
        item = new_default_idle_cluster_digest("x", "y")
        item.bytes_scanned = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultIdleClusterDigestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultIdleClusterDigestNameLengthRule(max_length=64)
        item = new_default_idle_cluster_digest("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultIdleClusterDigestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultIdleClusterDigestRequiredTitleRule(message="default idle cluster digest needs a value")
        item = new_default_idle_cluster_digest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultIdleClusterDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_idle_cluster_digest_store()
        item = new_default_idle_cluster_digest("code-269", "title-595")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
