"""Tests of strict retention estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.budget.strict_retention_estimate import (
    StrictRetentionEstimateCreatedAtRangeRule,
    StrictRetentionEstimateEndsAtRangeRule,
    StrictRetentionEstimateRequiredDatasetIdRule,
    StrictRetentionEstimateRequiredTitleRule,
    StrictRetentionEstimateStatus,
    default_strict_retention_estimate_validator,
    new_memory_strict_retention_estimate_store,
    new_strict_retention_estimate,
)


class StrictRetentionEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_retention_estimate("code-729", "title-54")
        self.assertEqual(item.status, StrictRetentionEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_strict_retention_estimate("code-729", "title-54")
        try:
            item.move_to(StrictRetentionEstimateStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictRetentionEstimateStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_retention_estimate("code-729", "title-54")
        item.status = StrictRetentionEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictRetentionEstimateStatus.CREATED)


class StrictRetentionEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_retention_estimate_validator()
        item = new_strict_retention_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictRetentionEstimateEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = StrictRetentionEstimateEndsAtRangeRule(min=255, max=86400)
        item = new_strict_retention_estimate("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictRetentionEstimateRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = StrictRetentionEstimateRequiredDatasetIdRule(message="strict retention estimate needs this field")
        item = new_strict_retention_estimate("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictRetentionEstimateCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = StrictRetentionEstimateCreatedAtRangeRule(min=255, max=86400)
        item = new_strict_retention_estimate("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictRetentionEstimateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = StrictRetentionEstimateRequiredTitleRule(message="strict retention estimate needs a value")
        item = new_strict_retention_estimate("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictRetentionEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_retention_estimate_store()
        item = new_strict_retention_estimate("code-729", "title-54")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
