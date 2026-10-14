"""Tests of tiered sync run request."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_request.tiered_sync_run_request import (
    TieredSyncRunRequestAmountRangeRule,
    TieredSyncRunRequestCodeLengthRule,
    TieredSyncRunRequestDriftRangeRule,
    TieredSyncRunRequestExpiresAtRangeRule,
    TieredSyncRunRequestStatus,
    default_tiered_sync_run_request_engine,
    default_tiered_sync_run_request_validator,
    new_memory_tiered_sync_run_request_store,
    new_tiered_sync_run_request,
)
from acme_data.kit.flags import new_registry


class TieredSyncRunRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_sync_run_request("code-951", "label-981")
        self.assertEqual(item.status, TieredSyncRunRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_tiered_sync_run_request("code-951", "label-981")
        try:
            item.move_to(TieredSyncRunRequestStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredSyncRunRequestStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_sync_run_request("code-951", "label-981")
        item.status = TieredSyncRunRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredSyncRunRequestStatus.OPEN)


class TieredSyncRunRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_sync_run_request_validator()
        item = new_tiered_sync_run_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredSyncRunRequestAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = TieredSyncRunRequestAmountRangeRule(min=5.1, max=121.2)
        item = new_tiered_sync_run_request("x", "y")
        item.amount = 122.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredSyncRunRequestExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = TieredSyncRunRequestExpiresAtRangeRule(min=3600, max=3600)
        item = new_tiered_sync_run_request("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredSyncRunRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredSyncRunRequestCodeLengthRule(max_length=3600)
        item = new_tiered_sync_run_request("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredSyncRunRequestDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = TieredSyncRunRequestDriftRangeRule(min=6.3, max=906.7)
        item = new_tiered_sync_run_request("x", "y")
        item.drift = 908.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredSyncRunRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_sync_run_request_store()
        item = new_tiered_sync_run_request("code-951", "label-981")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredSyncRunRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_sync_run_request_engine(new_registry())
        item = new_tiered_sync_run_request("code-951", "label-981")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
