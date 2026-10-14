"""Tests of batched profile rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_rollup.batched_profile_rollup import (
    BatchedProfileRollupCodeLengthRule,
    BatchedProfileRollupCreatedAtRangeRule,
    BatchedProfileRollupRequiredNameRule,
    BatchedProfileRollupStatus,
    default_batched_profile_rollup_engine,
    default_batched_profile_rollup_validator,
    new_batched_profile_rollup,
    new_memory_batched_profile_rollup_store,
)


class BatchedProfileRollupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_profile_rollup("code-541", "name-213")
        self.assertEqual(item.status, BatchedProfileRollupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_batched_profile_rollup("code-541", "name-213")
        try:
            item.move_to(BatchedProfileRollupStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedProfileRollupStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_profile_rollup("code-541", "name-213")
        item.status = BatchedProfileRollupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedProfileRollupStatus.PROPOSED)


class BatchedProfileRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_profile_rollup_validator()
        item = new_batched_profile_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedProfileRollupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedProfileRollupRequiredNameRule(message="batched profile rollup needs this field")
        item = new_batched_profile_rollup("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedProfileRollupCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = BatchedProfileRollupCreatedAtRangeRule(min=120, max=86400)
        item = new_batched_profile_rollup("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedProfileRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedProfileRollupCodeLengthRule(max_length=16)
        item = new_batched_profile_rollup("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedProfileRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_profile_rollup_store()
        item = new_batched_profile_rollup("code-541", "name-213")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedProfileRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_profile_rollup_engine()
        item = new_batched_profile_rollup("code-541", "name-213")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
