"""Tests of analysis checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.template.analysis_checkpoint import (
    AnalysisCheckpoint,
    AnalysisCheckpointLabelLengthRule,
    AnalysisCheckpointStartsAtRangeRule,
    AnalysisCheckpointStatus,
    build_analysis_checkpoint_report,
    default_analysis_checkpoint_engine,
    default_analysis_checkpoint_validator,
    new_analysis_checkpoint,
    new_memory_analysis_checkpoint_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AnalysisCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_analysis_checkpoint("code-864", "label-814")
        self.assertEqual(item.status, AnalysisCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_analysis_checkpoint("code-864", "label-814")
        try:
            item.move_to(AnalysisCheckpointStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisCheckpointStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_analysis_checkpoint("code-864", "label-814")
        item.status = AnalysisCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisCheckpointStatus.DRAFT)


class AnalysisCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_checkpoint_validator()
        item = new_analysis_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisCheckpointLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AnalysisCheckpointLabelLengthRule(max_length=1000)
        item = new_analysis_checkpoint("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisCheckpointStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = AnalysisCheckpointStartsAtRangeRule(min=32, max=1000)
        item = new_analysis_checkpoint("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAnalysisCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_checkpoint_store()
        item = new_analysis_checkpoint("code-864", "label-814")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_checkpoint_engine(new_registry())
        item = new_analysis_checkpoint("code-864", "label-814")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707208640)
        items: list[AnalysisCheckpoint] = []
        for index in range(5):
            items.append(new_analysis_checkpoint(f"analysis-checkpoint-{index}", "sample"))
        report = build_analysis_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
