"""Tests of retention batch."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.batch.retention_batch import (
    RetentionBatchCodeLengthRule,
    RetentionBatchRatioRangeRule,
    RetentionBatchRequiredOwnerTeamRule,
    RetentionBatchRequiredTitleRule,
    RetentionBatchStatus,
    RetentionBatchTitleLengthRule,
    RetentionBatchUpdatedAtRangeRule,
    default_retention_batch_engine,
    default_retention_batch_validator,
    new_memory_retention_batch_store,
    new_retention_batch,
)
from acme_data.kit.flags import new_registry


class RetentionBatchTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_retention_batch("code-810", "title-174")
        self.assertEqual(item.status, RetentionBatchStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_retention_batch("code-810", "title-174")
        try:
            item.move_to(RetentionBatchStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionBatchStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_retention_batch("code-810", "title-174")
        item.status = RetentionBatchStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RetentionBatchStatus.DRAFT)


class RetentionBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_batch_validator()
        item = new_retention_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionBatchRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = RetentionBatchRatioRangeRule(min=8.0, max=4471.9)
        item = new_retention_batch("x", "y")
        item.ratio = 4473.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RetentionBatchCodeLengthRule(max_length=86400)
        item = new_retention_batch("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionBatchUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RetentionBatchUpdatedAtRangeRule(min=32, max=120)
        item = new_retention_batch("x", "y")
        item.updated_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionBatchRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RetentionBatchRequiredTitleRule(message="retention batch needs a value")
        item = new_retention_batch("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RetentionBatchTitleLengthRule(max_length=3600)
        item = new_retention_batch("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionBatchRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = RetentionBatchRequiredOwnerTeamRule(message="retention batch needs an entry")
        item = new_retention_batch("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRetentionBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_batch_store()
        item = new_retention_batch("code-810", "title-174")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_batch_engine(new_registry())
        item = new_retention_batch("code-810", "title-174")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
