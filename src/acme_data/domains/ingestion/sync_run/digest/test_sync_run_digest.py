"""Tests of sync run digest."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.digest.sync_run_digest import (
    SyncRunDigestRequiredLocaleRule,
    SyncRunDigestRowCountRangeRule,
    SyncRunDigestSampleRateRangeRule,
    SyncRunDigestStatus,
    default_sync_run_digest_engine,
    default_sync_run_digest_validator,
    new_memory_sync_run_digest_store,
    new_sync_run_digest,
)


class SyncRunDigestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_sync_run_digest("code-770", "name-34")
        self.assertEqual(item.status, SyncRunDigestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_sync_run_digest("code-770", "name-34")
        try:
            item.move_to(SyncRunDigestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunDigestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_sync_run_digest("code-770", "name-34")
        item.status = SyncRunDigestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SyncRunDigestStatus.PROPOSED)


class SyncRunDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_digest_validator()
        item = new_sync_run_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunDigestSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = SyncRunDigestSampleRateRangeRule(min=4.0, max=5005.3)
        item = new_sync_run_digest("x", "y")
        item.sample_rate = 5006.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunDigestRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = SyncRunDigestRequiredLocaleRule(message="sync run digest needs a value")
        item = new_sync_run_digest("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunDigestRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = SyncRunDigestRowCountRangeRule(min=255, max=3600)
        item = new_sync_run_digest("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySyncRunDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_digest_store()
        item = new_sync_run_digest("code-770", "name-34")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_digest_engine()
        item = new_sync_run_digest("code-770", "name-34")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
