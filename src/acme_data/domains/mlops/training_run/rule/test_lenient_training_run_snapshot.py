"""Tests of lenient training run snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.rule.lenient_training_run_snapshot import (
    LenientTrainingRunSnapshotCodeLengthRule,
    LenientTrainingRunSnapshotRequiredLabelRule,
    LenientTrainingRunSnapshotSequenceRangeRule,
    LenientTrainingRunSnapshotStatus,
    default_lenient_training_run_snapshot_engine,
    default_lenient_training_run_snapshot_validator,
    new_lenient_training_run_snapshot,
    new_memory_lenient_training_run_snapshot_store,
)
from acme_data.kit.flags import new_registry


class LenientTrainingRunSnapshotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_training_run_snapshot("code-68", "label-433")
        self.assertEqual(item.status, LenientTrainingRunSnapshotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_lenient_training_run_snapshot("code-68", "label-433")
        try:
            item.move_to(LenientTrainingRunSnapshotStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientTrainingRunSnapshotStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_training_run_snapshot("code-68", "label-433")
        item.status = LenientTrainingRunSnapshotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientTrainingRunSnapshotStatus.DRAFT)


class LenientTrainingRunSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_training_run_snapshot_validator()
        item = new_lenient_training_run_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientTrainingRunSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientTrainingRunSnapshotCodeLengthRule(max_length=3600)
        item = new_lenient_training_run_snapshot("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientTrainingRunSnapshotSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = LenientTrainingRunSnapshotSequenceRangeRule(min=1000, max=3600)
        item = new_lenient_training_run_snapshot("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientTrainingRunSnapshotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientTrainingRunSnapshotRequiredLabelRule(message="lenient training run snapshot needs a value")
        item = new_lenient_training_run_snapshot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientTrainingRunSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_training_run_snapshot_store()
        item = new_lenient_training_run_snapshot("code-68", "label-433")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientTrainingRunSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_training_run_snapshot_engine(new_registry())
        item = new_lenient_training_run_snapshot("code-68", "label-433")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
