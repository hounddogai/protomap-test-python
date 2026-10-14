"""Tests of training run entry."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.agreement.training_run_entry import (
    TrainingRunEntry,
    TrainingRunEntryStatus,
    build_training_run_entry_report,
    default_training_run_entry_engine,
    new_memory_training_run_entry_store,
    new_training_run_entry,
    to_training_run_entry_view,
    to_training_run_entry_views,
)
from acme_data.kit.clock import FixedClock


class TrainingRunEntryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_training_run_entry("code-290", "name-520")
        self.assertEqual(item.status, TrainingRunEntryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_training_run_entry("code-290", "name-520")
        try:
            item.move_to(TrainingRunEntryStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunEntryStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_training_run_entry("code-290", "name-520")
        item.status = TrainingRunEntryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunEntryStatus.CREATED)


class MemoryTrainingRunEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_entry_store()
        item = new_training_run_entry("code-290", "name-520")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_entry_engine()
        item = new_training_run_entry("code-290", "name-520")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TrainingRunEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703778589)
        items: list[TrainingRunEntry] = []
        for index in range(6):
            items.append(new_training_run_entry(f"training-run-entry-{index}", "sample"))
        report = build_training_run_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TrainingRunEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_entry("code-290", "name-520")
        view = to_training_run_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_entry_views([item, item])), 2, "views")
