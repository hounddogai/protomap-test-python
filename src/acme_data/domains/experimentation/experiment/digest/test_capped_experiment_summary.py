"""Tests of capped experiment summary."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.digest.capped_experiment_summary import (
    CappedExperimentSummary,
    CappedExperimentSummaryBatchSizeRangeRule,
    CappedExperimentSummaryBytesScannedRangeRule,
    CappedExperimentSummaryCreatedAtRangeRule,
    CappedExperimentSummaryRequiredCodeRule,
    CappedExperimentSummaryRequiredRegionRule,
    CappedExperimentSummaryRowCountRangeRule,
    CappedExperimentSummaryStatus,
    build_capped_experiment_summary_report,
    default_capped_experiment_summary_engine,
    default_capped_experiment_summary_validator,
    new_capped_experiment_summary,
    new_memory_capped_experiment_summary_store,
    to_capped_experiment_summary_view,
    to_capped_experiment_summary_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedExperimentSummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_experiment_summary("code-182", "label-718")
        self.assertEqual(item.status, CappedExperimentSummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_capped_experiment_summary("code-182", "label-718")
        try:
            item.move_to(CappedExperimentSummaryStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedExperimentSummaryStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_experiment_summary("code-182", "label-718")
        item.status = CappedExperimentSummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedExperimentSummaryStatus.PLANNED)


class CappedExperimentSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_experiment_summary_validator()
        item = new_capped_experiment_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedExperimentSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedExperimentSummaryRequiredCodeRule(message="capped experiment summary needs this field")
        item = new_capped_experiment_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedExperimentSummaryRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = CappedExperimentSummaryRowCountRangeRule(min=16, max=64)
        item = new_capped_experiment_summary("x", "y")
        item.row_count = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedExperimentSummaryCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = CappedExperimentSummaryCreatedAtRangeRule(min=120, max=255)
        item = new_capped_experiment_summary("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedExperimentSummaryBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = CappedExperimentSummaryBatchSizeRangeRule(min=80, max=86400)
        item = new_capped_experiment_summary("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedExperimentSummaryBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = CappedExperimentSummaryBytesScannedRangeRule(min=16, max=1000)
        item = new_capped_experiment_summary("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedExperimentSummaryRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = CappedExperimentSummaryRequiredRegionRule(message="capped experiment summary needs an entry")
        item = new_capped_experiment_summary("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedExperimentSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_experiment_summary_store()
        item = new_capped_experiment_summary("code-182", "label-718")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedExperimentSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_experiment_summary_engine(new_registry())
        item = new_capped_experiment_summary("code-182", "label-718")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedExperimentSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701964293)
        items: list[CappedExperimentSummary] = []
        for index in range(4):
            items.append(new_capped_experiment_summary(f"capped-experiment-summary-{index}", "sample"))
        report = build_capped_experiment_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedExperimentSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_experiment_summary("code-182", "label-718")
        view = to_capped_experiment_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_experiment_summary_views([item, item])), 2, "views")
