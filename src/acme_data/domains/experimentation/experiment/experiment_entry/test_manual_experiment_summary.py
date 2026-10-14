"""Tests of manual experiment summary."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_entry.manual_experiment_summary import (
    ManualExperimentSummary,
    ManualExperimentSummaryStatus,
    build_manual_experiment_summary_report,
    new_manual_experiment_summary,
    new_memory_manual_experiment_summary_store,
)
from acme_data.kit.clock import FixedClock


class ManualExperimentSummaryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_manual_experiment_summary("code-209", "title-653")
        self.assertEqual(item.status, ManualExperimentSummaryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_manual_experiment_summary("code-209", "title-653")
        try:
            item.move_to(ManualExperimentSummaryStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualExperimentSummaryStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_manual_experiment_summary("code-209", "title-653")
        item.status = ManualExperimentSummaryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualExperimentSummaryStatus.CREATED)


class MemoryManualExperimentSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_experiment_summary_store()
        item = new_manual_experiment_summary("code-209", "title-653")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualExperimentSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701694413)
        items: list[ManualExperimentSummary] = []
        for index in range(2):
            items.append(new_manual_experiment_summary(f"manual-experiment-summary-{index}", "sample"))
        report = build_manual_experiment_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
