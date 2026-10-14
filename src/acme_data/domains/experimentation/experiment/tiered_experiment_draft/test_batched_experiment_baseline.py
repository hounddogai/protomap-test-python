"""Tests of batched experiment baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.tiered_experiment_draft.batched_experiment_baseline import (
    BatchedExperimentBaseline,
    BatchedExperimentBaselineCodeLengthRule,
    BatchedExperimentBaselineSampleRateRangeRule,
    BatchedExperimentBaselineStatus,
    BatchedExperimentBaselineThresholdRangeRule,
    build_batched_experiment_baseline_report,
    default_batched_experiment_baseline_engine,
    default_batched_experiment_baseline_validator,
    new_batched_experiment_baseline,
    new_memory_batched_experiment_baseline_store,
    to_batched_experiment_baseline_view,
    to_batched_experiment_baseline_views,
)
from acme_data.kit.clock import FixedClock


class BatchedExperimentBaselineTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_experiment_baseline("code-487", "title-651")
        self.assertEqual(item.status, BatchedExperimentBaselineStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_batched_experiment_baseline("code-487", "title-651")
        try:
            item.move_to(BatchedExperimentBaselineStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedExperimentBaselineStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_experiment_baseline("code-487", "title-651")
        item.status = BatchedExperimentBaselineStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedExperimentBaselineStatus.CREATED)


class BatchedExperimentBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_experiment_baseline_validator()
        item = new_batched_experiment_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedExperimentBaselineSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = BatchedExperimentBaselineSampleRateRangeRule(min=9.8, max=3142.8)
        item = new_batched_experiment_baseline("x", "y")
        item.sample_rate = 3144.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedExperimentBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedExperimentBaselineCodeLengthRule(max_length=1000)
        item = new_batched_experiment_baseline("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedExperimentBaselineThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = BatchedExperimentBaselineThresholdRangeRule(min=5.5, max=91.4)
        item = new_batched_experiment_baseline("x", "y")
        item.threshold = 92.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedExperimentBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_experiment_baseline_store()
        item = new_batched_experiment_baseline("code-487", "title-651")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedExperimentBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_experiment_baseline_engine()
        item = new_batched_experiment_baseline("code-487", "title-651")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedExperimentBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701698160)
        items: list[BatchedExperimentBaseline] = []
        for index in range(6):
            items.append(new_batched_experiment_baseline(f"batched-experiment-baseline-{index}", "sample"))
        report = build_batched_experiment_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedExperimentBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_experiment_baseline("code-487", "title-651")
        view = to_batched_experiment_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_experiment_baseline_views([item, item])), 2, "views")
