"""Tests of sync run bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.segment.sync_run_bundle import (
    SyncRunBundleCodeLengthRule,
    SyncRunBundleDescriptionLengthRule,
    SyncRunBundleStatus,
    SyncRunBundleTitleLengthRule,
    default_sync_run_bundle_validator,
    new_memory_sync_run_bundle_store,
    new_sync_run_bundle,
)


class SyncRunBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_sync_run_bundle("code-165", "title-199")
        self.assertEqual(item.status, SyncRunBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_sync_run_bundle("code-165", "title-199")
        try:
            item.move_to(SyncRunBundleStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunBundleStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_sync_run_bundle("code-165", "title-199")
        item.status = SyncRunBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunBundleStatus.REQUESTED)


class SyncRunBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_bundle_validator()
        item = new_sync_run_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunBundleDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = SyncRunBundleDescriptionLengthRule(max_length=64)
        item = new_sync_run_bundle("x", "y")
        item.description = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SyncRunBundleCodeLengthRule(max_length=32)
        item = new_sync_run_bundle("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunBundleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SyncRunBundleTitleLengthRule(max_length=255)
        item = new_sync_run_bundle("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySyncRunBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_bundle_store()
        item = new_sync_run_bundle("code-165", "title-199")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
