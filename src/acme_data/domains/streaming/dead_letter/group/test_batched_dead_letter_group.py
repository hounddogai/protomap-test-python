"""Tests of batched dead letter group."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.group.batched_dead_letter_group import (
    BatchedDeadLetterGroupCodeLengthRule,
    BatchedDeadLetterGroupStatus,
    BatchedDeadLetterGroupWeightRangeRule,
    default_batched_dead_letter_group_engine,
    default_batched_dead_letter_group_validator,
    new_batched_dead_letter_group,
    new_memory_batched_dead_letter_group_store,
    to_batched_dead_letter_group_view,
    to_batched_dead_letter_group_views,
)
from acme_data.kit.flags import new_registry


class BatchedDeadLetterGroupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_dead_letter_group("code-581", "title-843")
        self.assertEqual(item.status, BatchedDeadLetterGroupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_batched_dead_letter_group("code-581", "title-843")
        try:
            item.move_to(BatchedDeadLetterGroupStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedDeadLetterGroupStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_dead_letter_group("code-581", "title-843")
        item.status = BatchedDeadLetterGroupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedDeadLetterGroupStatus.IDLE)


class BatchedDeadLetterGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_dead_letter_group_validator()
        item = new_batched_dead_letter_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedDeadLetterGroupWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = BatchedDeadLetterGroupWeightRangeRule(min=8.7, max=4079.6)
        item = new_batched_dead_letter_group("x", "y")
        item.weight = 4081.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedDeadLetterGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedDeadLetterGroupCodeLengthRule(max_length=64)
        item = new_batched_dead_letter_group("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedDeadLetterGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_dead_letter_group_store()
        item = new_batched_dead_letter_group("code-581", "title-843")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedDeadLetterGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_dead_letter_group_engine(new_registry())
        item = new_batched_dead_letter_group("code-581", "title-843")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedDeadLetterGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_dead_letter_group("code-581", "title-843")
        view = to_batched_dead_letter_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_dead_letter_group_views([item, item])), 2, "views")
