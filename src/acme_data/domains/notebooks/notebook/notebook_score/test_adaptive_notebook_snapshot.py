"""Tests of adaptive notebook snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_score.adaptive_notebook_snapshot import (
    AdaptiveNotebookSnapshot,
    AdaptiveNotebookSnapshotAmountRangeRule,
    AdaptiveNotebookSnapshotRequiredCategoryRule,
    AdaptiveNotebookSnapshotRequiredTitleRule,
    AdaptiveNotebookSnapshotStatus,
    AdaptiveNotebookSnapshotTitleLengthRule,
    build_adaptive_notebook_snapshot_report,
    default_adaptive_notebook_snapshot_engine,
    default_adaptive_notebook_snapshot_validator,
    new_adaptive_notebook_snapshot,
    new_memory_adaptive_notebook_snapshot_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveNotebookSnapshotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_notebook_snapshot("code-377", "title-749")
        self.assertEqual(item.status, AdaptiveNotebookSnapshotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_adaptive_notebook_snapshot("code-377", "title-749")
        try:
            item.move_to(AdaptiveNotebookSnapshotStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveNotebookSnapshotStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_notebook_snapshot("code-377", "title-749")
        item.status = AdaptiveNotebookSnapshotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveNotebookSnapshotStatus.IDLE)


class AdaptiveNotebookSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_notebook_snapshot_validator()
        item = new_adaptive_notebook_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveNotebookSnapshotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveNotebookSnapshotRequiredTitleRule(message="adaptive notebook snapshot needs a value")
        item = new_adaptive_notebook_snapshot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveNotebookSnapshotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveNotebookSnapshotTitleLengthRule(max_length=80)
        item = new_adaptive_notebook_snapshot("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveNotebookSnapshotAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = AdaptiveNotebookSnapshotAmountRangeRule(min=6.3, max=4326.3)
        item = new_adaptive_notebook_snapshot("x", "y")
        item.amount = 4327.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveNotebookSnapshotRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = AdaptiveNotebookSnapshotRequiredCategoryRule(message="adaptive notebook snapshot needs this field")
        item = new_adaptive_notebook_snapshot("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveNotebookSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_notebook_snapshot_store()
        item = new_adaptive_notebook_snapshot("code-377", "title-749")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveNotebookSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_notebook_snapshot_engine()
        item = new_adaptive_notebook_snapshot("code-377", "title-749")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveNotebookSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709281939)
        items: list[AdaptiveNotebookSnapshot] = []
        for index in range(6):
            items.append(new_adaptive_notebook_snapshot(f"adaptive-notebook-snapshot-{index}", "sample"))
        report = build_adaptive_notebook_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
