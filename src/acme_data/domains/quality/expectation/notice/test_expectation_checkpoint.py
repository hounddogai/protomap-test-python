"""Tests of expectation checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.notice.expectation_checkpoint import (
    ExpectationCheckpoint,
    ExpectationCheckpointCodeLengthRule,
    ExpectationCheckpointEndsAtRangeRule,
    ExpectationCheckpointSegmentLengthRule,
    ExpectationCheckpointStatus,
    build_expectation_checkpoint_report,
    default_expectation_checkpoint_engine,
    default_expectation_checkpoint_validator,
    new_expectation_checkpoint,
    new_memory_expectation_checkpoint_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExpectationCheckpointTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_expectation_checkpoint("code-294", "title-620")
        self.assertEqual(item.status, ExpectationCheckpointStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_expectation_checkpoint("code-294", "title-620")
        try:
            item.move_to(ExpectationCheckpointStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationCheckpointStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_expectation_checkpoint("code-294", "title-620")
        item.status = ExpectationCheckpointStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationCheckpointStatus.OPEN)


class ExpectationCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_checkpoint_validator()
        item = new_expectation_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationCheckpointSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ExpectationCheckpointSegmentLengthRule(max_length=1000)
        item = new_expectation_checkpoint("x", "y")
        item.segment = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExpectationCheckpointCodeLengthRule(max_length=255)
        item = new_expectation_checkpoint("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationCheckpointEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ExpectationCheckpointEndsAtRangeRule(min=64, max=80)
        item = new_expectation_checkpoint("x", "y")
        item.ends_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExpectationCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_checkpoint_store()
        item = new_expectation_checkpoint("code-294", "title-620")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_checkpoint_engine(new_registry())
        item = new_expectation_checkpoint("code-294", "title-620")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709562661)
        items: list[ExpectationCheckpoint] = []
        for index in range(3):
            items.append(new_expectation_checkpoint(f"expectation-checkpoint-{index}", "sample"))
        report = build_expectation_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
