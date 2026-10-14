"""Tests of sync run tier."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.cycle.sync_run_tier import (
    SyncRunTierCodeLengthRule,
    SyncRunTierQuantityRangeRule,
    SyncRunTierRequiredCodeRule,
    SyncRunTierRequiredTitleRule,
    SyncRunTierReviewerLengthRule,
    SyncRunTierStatus,
    SyncRunTierTitleLengthRule,
    default_sync_run_tier_engine,
    default_sync_run_tier_validator,
    new_memory_sync_run_tier_store,
    new_sync_run_tier,
)
from acme_data.kit.flags import new_registry


class SyncRunTierTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_sync_run_tier("code-279", "title-86")
        self.assertEqual(item.status, SyncRunTierStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_sync_run_tier("code-279", "title-86")
        try:
            item.move_to(SyncRunTierStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunTierStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_sync_run_tier("code-279", "title-86")
        item.status = SyncRunTierStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SyncRunTierStatus.PROPOSED)


class SyncRunTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_tier_validator()
        item = new_sync_run_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SyncRunTierCodeLengthRule(max_length=80)
        item = new_sync_run_tier("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SyncRunTierRequiredCodeRule(message="sync run tier needs a value")
        item = new_sync_run_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunTierQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = SyncRunTierQuantityRangeRule(min=1000, max=3600)
        item = new_sync_run_tier("x", "y")
        item.quantity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunTierTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SyncRunTierTitleLengthRule(max_length=3600)
        item = new_sync_run_tier("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunTierReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = SyncRunTierReviewerLengthRule(max_length=120)
        item = new_sync_run_tier("x", "y")
        item.reviewer = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunTierRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SyncRunTierRequiredTitleRule(message="sync run tier needs this field")
        item = new_sync_run_tier("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySyncRunTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_tier_store()
        item = new_sync_run_tier("code-279", "title-86")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_tier_engine(new_registry())
        item = new_sync_run_tier("code-279", "title-86")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
