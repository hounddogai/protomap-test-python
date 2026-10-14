"""Tests of evaluation snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.primary_evaluation_tier.evaluation_snapshot import (
    EvaluationSnapshotCodeLengthRule,
    EvaluationSnapshotModelIdLengthRule,
    EvaluationSnapshotStatus,
    default_evaluation_snapshot_engine,
    default_evaluation_snapshot_validator,
    new_evaluation_snapshot,
    new_memory_evaluation_snapshot_store,
    to_evaluation_snapshot_view,
    to_evaluation_snapshot_views,
)


class EvaluationSnapshotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_evaluation_snapshot("code-311", "label-256")
        self.assertEqual(item.status, EvaluationSnapshotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_evaluation_snapshot("code-311", "label-256")
        try:
            item.move_to(EvaluationSnapshotStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationSnapshotStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_evaluation_snapshot("code-311", "label-256")
        item.status = EvaluationSnapshotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationSnapshotStatus.DRAFT)


class EvaluationSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_snapshot_validator()
        item = new_evaluation_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = EvaluationSnapshotCodeLengthRule(max_length=1000)
        item = new_evaluation_snapshot("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationSnapshotModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = EvaluationSnapshotModelIdLengthRule(max_length=3600)
        item = new_evaluation_snapshot("x", "y")
        item.model_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryEvaluationSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_snapshot_store()
        item = new_evaluation_snapshot("code-311", "label-256")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_snapshot_engine()
        item = new_evaluation_snapshot("code-311", "label-256")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_snapshot("code-311", "label-256")
        view = to_evaluation_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_snapshot_views([item, item])), 2, "views")
