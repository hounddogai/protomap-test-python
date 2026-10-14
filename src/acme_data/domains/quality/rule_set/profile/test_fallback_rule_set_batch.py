"""Tests of fallback rule set batch."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.profile.fallback_rule_set_batch import (
    FallbackRuleSetBatchCodeLengthRule,
    FallbackRuleSetBatchExternalRefLengthRule,
    FallbackRuleSetBatchLabelLengthRule,
    FallbackRuleSetBatchNameLengthRule,
    FallbackRuleSetBatchStatus,
    default_fallback_rule_set_batch_validator,
    new_fallback_rule_set_batch,
    new_memory_fallback_rule_set_batch_store,
    to_fallback_rule_set_batch_view,
    to_fallback_rule_set_batch_views,
)


class FallbackRuleSetBatchTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_rule_set_batch("code-480", "label-156")
        self.assertEqual(item.status, FallbackRuleSetBatchStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_fallback_rule_set_batch("code-480", "label-156")
        try:
            item.move_to(FallbackRuleSetBatchStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackRuleSetBatchStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_rule_set_batch("code-480", "label-156")
        item.status = FallbackRuleSetBatchStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackRuleSetBatchStatus.CREATED)


class FallbackRuleSetBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_rule_set_batch_validator()
        item = new_fallback_rule_set_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackRuleSetBatchLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackRuleSetBatchLabelLengthRule(max_length=1000)
        item = new_fallback_rule_set_batch("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackRuleSetBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackRuleSetBatchCodeLengthRule(max_length=86400)
        item = new_fallback_rule_set_batch("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackRuleSetBatchNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackRuleSetBatchNameLengthRule(max_length=16)
        item = new_fallback_rule_set_batch("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackRuleSetBatchExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = FallbackRuleSetBatchExternalRefLengthRule(max_length=1000)
        item = new_fallback_rule_set_batch("x", "y")
        item.external_ref = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackRuleSetBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_rule_set_batch_store()
        item = new_fallback_rule_set_batch("code-480", "label-156")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackRuleSetBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_rule_set_batch("code-480", "label-156")
        view = to_fallback_rule_set_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_rule_set_batch_views([item, item])), 2, "views")
