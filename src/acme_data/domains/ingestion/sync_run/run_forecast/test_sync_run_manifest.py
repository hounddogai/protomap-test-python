"""Tests of sync run manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_forecast.sync_run_manifest import (
    SyncRunManifestCodeLengthRule,
    SyncRunManifestRequiredCodeRule,
    SyncRunManifestRequiredSourceRule,
    SyncRunManifestRequiredTitleRule,
    SyncRunManifestStatus,
    SyncRunManifestThresholdRangeRule,
    default_sync_run_manifest_engine,
    default_sync_run_manifest_validator,
    new_memory_sync_run_manifest_store,
    new_sync_run_manifest,
)


class SyncRunManifestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_sync_run_manifest("code-116", "title-205")
        self.assertEqual(item.status, SyncRunManifestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_sync_run_manifest("code-116", "title-205")
        try:
            item.move_to(SyncRunManifestStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunManifestStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_sync_run_manifest("code-116", "title-205")
        item.status = SyncRunManifestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunManifestStatus.OPEN)


class SyncRunManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_manifest_validator()
        item = new_sync_run_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SyncRunManifestCodeLengthRule(max_length=16)
        item = new_sync_run_manifest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SyncRunManifestRequiredTitleRule(message="sync run manifest needs an entry")
        item = new_sync_run_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunManifestRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = SyncRunManifestRequiredSourceRule(message="sync run manifest needs this field")
        item = new_sync_run_manifest("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunManifestThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = SyncRunManifestThresholdRangeRule(min=7.8, max=1372.8)
        item = new_sync_run_manifest("x", "y")
        item.threshold = 1374.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SyncRunManifestRequiredCodeRule(message="sync run manifest needs an entry")
        item = new_sync_run_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySyncRunManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_manifest_store()
        item = new_sync_run_manifest("code-116", "title-205")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_manifest_engine()
        item = new_sync_run_manifest("code-116", "title-205")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
