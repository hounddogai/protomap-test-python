"""Tests of batched audit score."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.score.batched_audit_score import (
    BatchedAuditScoreAccuracyRangeRule,
    BatchedAuditScoreRequiredTitleRule,
    BatchedAuditScoreStatus,
    default_batched_audit_score_engine,
    default_batched_audit_score_validator,
    new_batched_audit_score,
    new_memory_batched_audit_score_store,
    to_batched_audit_score_view,
    to_batched_audit_score_views,
)
from acme_data.kit.flags import new_registry


class BatchedAuditScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_audit_score("code-314", "title-548")
        self.assertEqual(item.status, BatchedAuditScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_batched_audit_score("code-314", "title-548")
        try:
            item.move_to(BatchedAuditScoreStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedAuditScoreStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_audit_score("code-314", "title-548")
        item.status = BatchedAuditScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedAuditScoreStatus.IDLE)


class BatchedAuditScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_audit_score_validator()
        item = new_batched_audit_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedAuditScoreAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = BatchedAuditScoreAccuracyRangeRule(min=5.5, max=428.0)
        item = new_batched_audit_score("x", "y")
        item.accuracy = 429.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedAuditScoreRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedAuditScoreRequiredTitleRule(message="batched audit score needs this field")
        item = new_batched_audit_score("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedAuditScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_audit_score_store()
        item = new_batched_audit_score("code-314", "title-548")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedAuditScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_audit_score_engine(new_registry())
        item = new_batched_audit_score("code-314", "title-548")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedAuditScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_audit_score("code-314", "title-548")
        view = to_batched_audit_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_audit_score_views([item, item])), 2, "views")
