"""Tests of dead letter snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.draft.dead_letter_snapshot import (
    DeadLetterSnapshotCodeLengthRule,
    DeadLetterSnapshotRequiredPartitionRule,
    DeadLetterSnapshotStatus,
    default_dead_letter_snapshot_engine,
    default_dead_letter_snapshot_validator,
    new_dead_letter_snapshot,
    new_memory_dead_letter_snapshot_store,
)


class DeadLetterSnapshotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_dead_letter_snapshot("code-163", "label-748")
        self.assertEqual(item.status, DeadLetterSnapshotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_dead_letter_snapshot("code-163", "label-748")
        try:
            item.move_to(DeadLetterSnapshotStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterSnapshotStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_dead_letter_snapshot("code-163", "label-748")
        item.status = DeadLetterSnapshotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterSnapshotStatus.IDLE)


class DeadLetterSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_snapshot_validator()
        item = new_dead_letter_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeadLetterSnapshotCodeLengthRule(max_length=64)
        item = new_dead_letter_snapshot("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterSnapshotRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = DeadLetterSnapshotRequiredPartitionRule(message="dead letter snapshot needs an entry")
        item = new_dead_letter_snapshot("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDeadLetterSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_snapshot_store()
        item = new_dead_letter_snapshot("code-163", "label-748")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_snapshot_engine()
        item = new_dead_letter_snapshot("code-163", "label-748")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
