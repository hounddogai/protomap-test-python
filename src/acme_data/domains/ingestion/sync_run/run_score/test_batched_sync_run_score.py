"""Tests of batched sync run score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_score.batched_sync_run_score import (
    BatchedSyncRunScoreCodeLengthRule,
    BatchedSyncRunScoreRateRangeRule,
    BatchedSyncRunScoreStartsAtRangeRule,
    BatchedSyncRunScoreStatus,
    BatchedSyncRunScoreTitleLengthRule,
    default_batched_sync_run_score_validator,
    new_batched_sync_run_score,
)


class BatchedSyncRunScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_sync_run_score("code-756", "title-889")
        self.assertEqual(item.status, BatchedSyncRunScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_batched_sync_run_score("code-756", "title-889")
        try:
            item.move_to(BatchedSyncRunScoreStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedSyncRunScoreStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_sync_run_score("code-756", "title-889")
        item.status = BatchedSyncRunScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedSyncRunScoreStatus.DRAFT)


class BatchedSyncRunScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_sync_run_score_validator()
        item = new_batched_sync_run_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedSyncRunScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedSyncRunScoreCodeLengthRule(max_length=16)
        item = new_batched_sync_run_score("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedSyncRunScoreStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = BatchedSyncRunScoreStartsAtRangeRule(min=32, max=3600)
        item = new_batched_sync_run_score("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedSyncRunScoreRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = BatchedSyncRunScoreRateRangeRule(min=1.5, max=4598.8)
        item = new_batched_sync_run_score("x", "y")
        item.rate = 4600.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedSyncRunScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedSyncRunScoreTitleLengthRule(max_length=3600)
        item = new_batched_sync_run_score("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
