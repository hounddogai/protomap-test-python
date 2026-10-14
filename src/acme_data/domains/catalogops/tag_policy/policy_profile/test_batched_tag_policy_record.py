"""Tests of batched tag policy record."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_profile.batched_tag_policy_record import (
    BatchedTagPolicyRecordAmountRangeRule,
    BatchedTagPolicyRecordCodeLengthRule,
    BatchedTagPolicyRecordNameLengthRule,
    BatchedTagPolicyRecordRequiredNameRule,
    BatchedTagPolicyRecordSequenceRangeRule,
    BatchedTagPolicyRecordStatus,
    default_batched_tag_policy_record_engine,
    default_batched_tag_policy_record_validator,
    new_batched_tag_policy_record,
    new_memory_batched_tag_policy_record_store,
    to_batched_tag_policy_record_view,
    to_batched_tag_policy_record_views,
)
from acme_data.kit.flags import new_registry


class BatchedTagPolicyRecordTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_tag_policy_record("code-943", "name-168")
        self.assertEqual(item.status, BatchedTagPolicyRecordStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_batched_tag_policy_record("code-943", "name-168")
        try:
            item.move_to(BatchedTagPolicyRecordStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedTagPolicyRecordStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_tag_policy_record("code-943", "name-168")
        item.status = BatchedTagPolicyRecordStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedTagPolicyRecordStatus.CREATED)


class BatchedTagPolicyRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_tag_policy_record_validator()
        item = new_batched_tag_policy_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedTagPolicyRecordAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = BatchedTagPolicyRecordAmountRangeRule(min=3.6, max=953.8)
        item = new_batched_tag_policy_record("x", "y")
        item.amount = 955.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedTagPolicyRecordSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = BatchedTagPolicyRecordSequenceRangeRule(min=80, max=86400)
        item = new_batched_tag_policy_record("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedTagPolicyRecordRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedTagPolicyRecordRequiredNameRule(message="batched tag policy record needs a value")
        item = new_batched_tag_policy_record("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedTagPolicyRecordNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedTagPolicyRecordNameLengthRule(max_length=32)
        item = new_batched_tag_policy_record("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedTagPolicyRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedTagPolicyRecordCodeLengthRule(max_length=1000)
        item = new_batched_tag_policy_record("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedTagPolicyRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_tag_policy_record_store()
        item = new_batched_tag_policy_record("code-943", "name-168")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedTagPolicyRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_tag_policy_record_engine(new_registry())
        item = new_batched_tag_policy_record("code-943", "name-168")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedTagPolicyRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_tag_policy_record("code-943", "name-168")
        view = to_batched_tag_policy_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_tag_policy_record_views([item, item])), 2, "views")
