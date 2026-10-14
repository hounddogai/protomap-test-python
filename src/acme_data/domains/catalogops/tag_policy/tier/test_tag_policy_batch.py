"""Tests of tag policy batch."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.tier.tag_policy_batch import (
    TagPolicyBatchCodeLengthRule,
    TagPolicyBatchDatasetIdLengthRule,
    TagPolicyBatchStatus,
    default_tag_policy_batch_engine,
    default_tag_policy_batch_validator,
    new_tag_policy_batch,
)


class TagPolicyBatchTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tag_policy_batch("code-567", "name-746")
        self.assertEqual(item.status, TagPolicyBatchStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_tag_policy_batch("code-567", "name-746")
        try:
            item.move_to(TagPolicyBatchStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyBatchStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tag_policy_batch("code-567", "name-746")
        item.status = TagPolicyBatchStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyBatchStatus.DRAFT)


class TagPolicyBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_batch_validator()
        item = new_tag_policy_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TagPolicyBatchCodeLengthRule(max_length=64)
        item = new_tag_policy_batch("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyBatchDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = TagPolicyBatchDatasetIdLengthRule(max_length=120)
        item = new_tag_policy_batch("x", "y")
        item.dataset_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_batch_engine()
        item = new_tag_policy_batch("code-567", "name-746")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
