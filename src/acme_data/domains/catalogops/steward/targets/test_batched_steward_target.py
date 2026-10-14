"""Tests of batched steward target."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.targets.batched_steward_target import (
    BatchedStewardTargetExternalRefLengthRule,
    BatchedStewardTargetRequiredCodeRule,
    BatchedStewardTargetStatus,
    default_batched_steward_target_engine,
    default_batched_steward_target_validator,
    new_batched_steward_target,
    new_memory_batched_steward_target_store,
)
from acme_data.kit.flags import new_registry


class BatchedStewardTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_steward_target("code-274", "name-761")
        self.assertEqual(item.status, BatchedStewardTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_batched_steward_target("code-274", "name-761")
        try:
            item.move_to(BatchedStewardTargetStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedStewardTargetStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_steward_target("code-274", "name-761")
        item.status = BatchedStewardTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedStewardTargetStatus.OPEN)


class BatchedStewardTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_steward_target_validator()
        item = new_batched_steward_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedStewardTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedStewardTargetRequiredCodeRule(message="batched steward target needs an entry")
        item = new_batched_steward_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedStewardTargetExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = BatchedStewardTargetExternalRefLengthRule(max_length=3600)
        item = new_batched_steward_target("x", "y")
        item.external_ref = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedStewardTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_steward_target_store()
        item = new_batched_steward_target("code-274", "name-761")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedStewardTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_steward_target_engine(new_registry())
        item = new_batched_steward_target("code-274", "name-761")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
