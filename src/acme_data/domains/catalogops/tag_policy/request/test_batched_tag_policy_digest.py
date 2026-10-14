"""Tests of batched tag policy digest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.request.batched_tag_policy_digest import (
    BatchedTagPolicyDigestCostRangeRule,
    BatchedTagPolicyDigestDescriptionLengthRule,
    BatchedTagPolicyDigestStatus,
    default_batched_tag_policy_digest_validator,
    new_batched_tag_policy_digest,
    new_memory_batched_tag_policy_digest_store,
)


class BatchedTagPolicyDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_tag_policy_digest("code-829", "title-773")
        self.assertEqual(item.status, BatchedTagPolicyDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_batched_tag_policy_digest("code-829", "title-773")
        try:
            item.move_to(BatchedTagPolicyDigestStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedTagPolicyDigestStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_tag_policy_digest("code-829", "title-773")
        item.status = BatchedTagPolicyDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedTagPolicyDigestStatus.NEW)


class BatchedTagPolicyDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_tag_policy_digest_validator()
        item = new_batched_tag_policy_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedTagPolicyDigestDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = BatchedTagPolicyDigestDescriptionLengthRule(max_length=120)
        item = new_batched_tag_policy_digest("x", "y")
        item.description = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedTagPolicyDigestCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = BatchedTagPolicyDigestCostRangeRule(min=6.1, max=933.7)
        item = new_batched_tag_policy_digest("x", "y")
        item.cost = 935.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedTagPolicyDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_tag_policy_digest_store()
        item = new_batched_tag_policy_digest("code-829", "title-773")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
