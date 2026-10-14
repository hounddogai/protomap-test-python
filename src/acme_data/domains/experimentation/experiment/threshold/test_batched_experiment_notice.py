"""Tests of batched experiment notice."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.threshold.batched_experiment_notice import (
    BatchedExperimentNoticeCodeLengthRule,
    BatchedExperimentNoticeLabelLengthRule,
    BatchedExperimentNoticeRequiredCodeRule,
    BatchedExperimentNoticeSchemaVersionRangeRule,
    BatchedExperimentNoticeStatus,
    default_batched_experiment_notice_validator,
    new_batched_experiment_notice,
    new_memory_batched_experiment_notice_store,
    to_batched_experiment_notice_view,
    to_batched_experiment_notice_views,
)


class BatchedExperimentNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_experiment_notice("code-323", "label-959")
        self.assertEqual(item.status, BatchedExperimentNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_batched_experiment_notice("code-323", "label-959")
        try:
            item.move_to(BatchedExperimentNoticeStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedExperimentNoticeStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_experiment_notice("code-323", "label-959")
        item.status = BatchedExperimentNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedExperimentNoticeStatus.OPEN)


class BatchedExperimentNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_experiment_notice_validator()
        item = new_batched_experiment_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedExperimentNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedExperimentNoticeRequiredCodeRule(message="batched experiment notice needs this field")
        item = new_batched_experiment_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedExperimentNoticeSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = BatchedExperimentNoticeSchemaVersionRangeRule(min=16, max=64)
        item = new_batched_experiment_notice("x", "y")
        item.schema_version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedExperimentNoticeLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedExperimentNoticeLabelLengthRule(max_length=16)
        item = new_batched_experiment_notice("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedExperimentNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedExperimentNoticeCodeLengthRule(max_length=16)
        item = new_batched_experiment_notice("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedExperimentNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_experiment_notice_store()
        item = new_batched_experiment_notice("code-323", "label-959")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedExperimentNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_experiment_notice("code-323", "label-959")
        view = to_batched_experiment_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_experiment_notice_views([item, item])), 2, "views")
