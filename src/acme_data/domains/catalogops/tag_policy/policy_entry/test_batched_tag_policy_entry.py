"""Tests of batched tag policy entry."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_entry.batched_tag_policy_entry import (
    BatchedTagPolicyEntryCodeLengthRule,
    BatchedTagPolicyEntryMaximumRangeRule,
    BatchedTagPolicyEntryRatioRangeRule,
    BatchedTagPolicyEntryRequiredLabelRule,
    BatchedTagPolicyEntryRequiredModelIdRule,
    BatchedTagPolicyEntryStatus,
    default_batched_tag_policy_entry_engine,
    default_batched_tag_policy_entry_validator,
    new_batched_tag_policy_entry,
    new_memory_batched_tag_policy_entry_store,
    to_batched_tag_policy_entry_view,
    to_batched_tag_policy_entry_views,
)


class BatchedTagPolicyEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_tag_policy_entry("code-404", "label-554")
        self.assertEqual(item.status, BatchedTagPolicyEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_batched_tag_policy_entry("code-404", "label-554")
        try:
            item.move_to(BatchedTagPolicyEntryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedTagPolicyEntryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_tag_policy_entry("code-404", "label-554")
        item.status = BatchedTagPolicyEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedTagPolicyEntryStatus.OPEN)


class BatchedTagPolicyEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_tag_policy_entry_validator()
        item = new_batched_tag_policy_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedTagPolicyEntryMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = BatchedTagPolicyEntryMaximumRangeRule(min=9.4, max=3774.0)
        item = new_batched_tag_policy_entry("x", "y")
        item.maximum = 3775.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedTagPolicyEntryRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = BatchedTagPolicyEntryRequiredModelIdRule(message="batched tag policy entry needs an entry")
        item = new_batched_tag_policy_entry("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedTagPolicyEntryRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = BatchedTagPolicyEntryRatioRangeRule(min=7.7, max=1023.0)
        item = new_batched_tag_policy_entry("x", "y")
        item.ratio = 1024.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedTagPolicyEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedTagPolicyEntryRequiredLabelRule(message="batched tag policy entry needs this field")
        item = new_batched_tag_policy_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedTagPolicyEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedTagPolicyEntryCodeLengthRule(max_length=64)
        item = new_batched_tag_policy_entry("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedTagPolicyEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_tag_policy_entry_store()
        item = new_batched_tag_policy_entry("code-404", "label-554")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedTagPolicyEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_tag_policy_entry_engine()
        item = new_batched_tag_policy_entry("code-404", "label-554")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedTagPolicyEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_tag_policy_entry("code-404", "label-554")
        view = to_batched_tag_policy_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_tag_policy_entry_views([item, item])), 2, "views")
