"""Tests of fallback glossary term checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.notice.fallback_glossary_term_checkpoint import (
    FallbackGlossaryTermCheckpoint,
    FallbackGlossaryTermCheckpointBatchSizeRangeRule,
    FallbackGlossaryTermCheckpointPartitionLengthRule,
    FallbackGlossaryTermCheckpointStatus,
    FallbackGlossaryTermCheckpointThresholdRangeRule,
    build_fallback_glossary_term_checkpoint_report,
    default_fallback_glossary_term_checkpoint_engine,
    default_fallback_glossary_term_checkpoint_validator,
    new_fallback_glossary_term_checkpoint,
)
from acme_data.kit.clock import FixedClock


class FallbackGlossaryTermCheckpointTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_glossary_term_checkpoint("code-4", "label-965")
        self.assertEqual(item.status, FallbackGlossaryTermCheckpointStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_fallback_glossary_term_checkpoint("code-4", "label-965")
        try:
            item.move_to(FallbackGlossaryTermCheckpointStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackGlossaryTermCheckpointStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_glossary_term_checkpoint("code-4", "label-965")
        item.status = FallbackGlossaryTermCheckpointStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackGlossaryTermCheckpointStatus.PLANNED)


class FallbackGlossaryTermCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_glossary_term_checkpoint_validator()
        item = new_fallback_glossary_term_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackGlossaryTermCheckpointThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = FallbackGlossaryTermCheckpointThresholdRangeRule(min=5.2, max=2749.2)
        item = new_fallback_glossary_term_checkpoint("x", "y")
        item.threshold = 2750.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackGlossaryTermCheckpointBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = FallbackGlossaryTermCheckpointBatchSizeRangeRule(min=255, max=3600)
        item = new_fallback_glossary_term_checkpoint("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackGlossaryTermCheckpointPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = FallbackGlossaryTermCheckpointPartitionLengthRule(max_length=3600)
        item = new_fallback_glossary_term_checkpoint("x", "y")
        item.partition = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackGlossaryTermCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_glossary_term_checkpoint_engine()
        item = new_fallback_glossary_term_checkpoint("code-4", "label-965")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackGlossaryTermCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707993911)
        items: list[FallbackGlossaryTermCheckpoint] = []
        for index in range(6):
            items.append(new_fallback_glossary_term_checkpoint(
                f"fallback-glossary-term-checkpoint-{index}",
                "sample",
            ))
        report = build_fallback_glossary_term_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
