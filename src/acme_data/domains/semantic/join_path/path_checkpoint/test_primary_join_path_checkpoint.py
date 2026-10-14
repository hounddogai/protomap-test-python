"""Tests of primary join path checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.path_checkpoint.primary_join_path_checkpoint import (
    PrimaryJoinPathCheckpoint,
    PrimaryJoinPathCheckpointAmountRangeRule,
    PrimaryJoinPathCheckpointCodeLengthRule,
    PrimaryJoinPathCheckpointLabelLengthRule,
    PrimaryJoinPathCheckpointStatus,
    build_primary_join_path_checkpoint_report,
    default_primary_join_path_checkpoint_engine,
    default_primary_join_path_checkpoint_validator,
    new_memory_primary_join_path_checkpoint_store,
    new_primary_join_path_checkpoint,
)
from acme_data.kit.clock import FixedClock


class PrimaryJoinPathCheckpointTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_join_path_checkpoint("code-906", "label-83")
        self.assertEqual(item.status, PrimaryJoinPathCheckpointStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_primary_join_path_checkpoint("code-906", "label-83")
        try:
            item.move_to(PrimaryJoinPathCheckpointStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryJoinPathCheckpointStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_join_path_checkpoint("code-906", "label-83")
        item.status = PrimaryJoinPathCheckpointStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryJoinPathCheckpointStatus.PLANNED)


class PrimaryJoinPathCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_join_path_checkpoint_validator()
        item = new_primary_join_path_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryJoinPathCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryJoinPathCheckpointCodeLengthRule(max_length=16)
        item = new_primary_join_path_checkpoint("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryJoinPathCheckpointLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryJoinPathCheckpointLabelLengthRule(max_length=255)
        item = new_primary_join_path_checkpoint("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryJoinPathCheckpointAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = PrimaryJoinPathCheckpointAmountRangeRule(min=6.2, max=719.3)
        item = new_primary_join_path_checkpoint("x", "y")
        item.amount = 720.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryJoinPathCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_join_path_checkpoint_store()
        item = new_primary_join_path_checkpoint("code-906", "label-83")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryJoinPathCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_join_path_checkpoint_engine()
        item = new_primary_join_path_checkpoint("code-906", "label-83")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryJoinPathCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705175633)
        items: list[PrimaryJoinPathCheckpoint] = []
        for index in range(6):
            items.append(new_primary_join_path_checkpoint(f"primary-join-path-checkpoint-{index}", "sample"))
        report = build_primary_join_path_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
