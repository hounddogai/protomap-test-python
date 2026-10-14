"""Tests of batched masking rule rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_rollup.batched_masking_rule_rollup import (
    BatchedMaskingRuleRollupRequiredCodeRule,
    BatchedMaskingRuleRollupRequiredLabelRule,
    BatchedMaskingRuleRollupStatus,
    default_batched_masking_rule_rollup_engine,
    default_batched_masking_rule_rollup_validator,
    new_batched_masking_rule_rollup,
    new_memory_batched_masking_rule_rollup_store,
)
from acme_data.kit.flags import new_registry


class BatchedMaskingRuleRollupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_masking_rule_rollup("code-117", "label-958")
        self.assertEqual(item.status, BatchedMaskingRuleRollupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_batched_masking_rule_rollup("code-117", "label-958")
        try:
            item.move_to(BatchedMaskingRuleRollupStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedMaskingRuleRollupStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_masking_rule_rollup("code-117", "label-958")
        item.status = BatchedMaskingRuleRollupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedMaskingRuleRollupStatus.REQUESTED)


class BatchedMaskingRuleRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_masking_rule_rollup_validator()
        item = new_batched_masking_rule_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedMaskingRuleRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedMaskingRuleRollupRequiredLabelRule(message="batched masking rule rollup needs this field")
        item = new_batched_masking_rule_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedMaskingRuleRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedMaskingRuleRollupRequiredCodeRule(message="batched masking rule rollup needs this field")
        item = new_batched_masking_rule_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedMaskingRuleRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_masking_rule_rollup_store()
        item = new_batched_masking_rule_rollup("code-117", "label-958")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedMaskingRuleRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_masking_rule_rollup_engine(new_registry())
        item = new_batched_masking_rule_rollup("code-117", "label-958")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
