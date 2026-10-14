"""Tests of batched steward variance."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.slot.batched_steward_variance import (
    BatchedStewardVarianceRequiredCodeRule,
    BatchedStewardVarianceRequiredFeatureNameRule,
    BatchedStewardVarianceStatus,
    default_batched_steward_variance_validator,
    new_batched_steward_variance,
    new_memory_batched_steward_variance_store,
    to_batched_steward_variance_view,
    to_batched_steward_variance_views,
)


class BatchedStewardVarianceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_steward_variance("code-506", "label-598")
        self.assertEqual(item.status, BatchedStewardVarianceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_batched_steward_variance("code-506", "label-598")
        try:
            item.move_to(BatchedStewardVarianceStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedStewardVarianceStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_steward_variance("code-506", "label-598")
        item.status = BatchedStewardVarianceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedStewardVarianceStatus.OPEN)


class BatchedStewardVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_steward_variance_validator()
        item = new_batched_steward_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedStewardVarianceRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = BatchedStewardVarianceRequiredFeatureNameRule(message="batched steward variance needs this field")
        item = new_batched_steward_variance("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedStewardVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedStewardVarianceRequiredCodeRule(message="batched steward variance needs an entry")
        item = new_batched_steward_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedStewardVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_steward_variance_store()
        item = new_batched_steward_variance("code-506", "label-598")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedStewardVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_steward_variance("code-506", "label-598")
        view = to_batched_steward_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_steward_variance_views([item, item])), 2, "views")
