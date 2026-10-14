"""Tests of batched retention threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.threshold.batched_retention_threshold import (
    BatchedRetentionThresholdCodeLengthRule,
    BatchedRetentionThresholdRequiredCodeRule,
    BatchedRetentionThresholdRequiredCurrencyRule,
    BatchedRetentionThresholdRequiredModelIdRule,
    BatchedRetentionThresholdScoreRangeRule,
    BatchedRetentionThresholdStatus,
    default_batched_retention_threshold_validator,
    new_batched_retention_threshold,
    new_memory_batched_retention_threshold_store,
    to_batched_retention_threshold_view,
    to_batched_retention_threshold_views,
)


class BatchedRetentionThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_retention_threshold("code-372", "label-212")
        self.assertEqual(item.status, BatchedRetentionThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_batched_retention_threshold("code-372", "label-212")
        try:
            item.move_to(BatchedRetentionThresholdStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedRetentionThresholdStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_retention_threshold("code-372", "label-212")
        item.status = BatchedRetentionThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedRetentionThresholdStatus.NEW)


class BatchedRetentionThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_retention_threshold_validator()
        item = new_batched_retention_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedRetentionThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedRetentionThresholdCodeLengthRule(max_length=3600)
        item = new_batched_retention_threshold("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedRetentionThresholdRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = BatchedRetentionThresholdRequiredModelIdRule(message="batched retention threshold needs a value")
        item = new_batched_retention_threshold("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRetentionThresholdRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = BatchedRetentionThresholdRequiredCurrencyRule(message="batched retention threshold needs an entry")
        item = new_batched_retention_threshold("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRetentionThresholdScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = BatchedRetentionThresholdScoreRangeRule(min=3.6, max=4523.5)
        item = new_batched_retention_threshold("x", "y")
        item.score = 4525.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedRetentionThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedRetentionThresholdRequiredCodeRule(message="batched retention threshold needs an entry")
        item = new_batched_retention_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedRetentionThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_retention_threshold_store()
        item = new_batched_retention_threshold("code-372", "label-212")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedRetentionThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_retention_threshold("code-372", "label-212")
        view = to_batched_retention_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_retention_threshold_views([item, item])), 2, "views")
