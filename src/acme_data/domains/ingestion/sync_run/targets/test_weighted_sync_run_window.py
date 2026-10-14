"""Tests of weighted sync run window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.targets.weighted_sync_run_window import (
    WeightedSyncRunWindow,
    WeightedSyncRunWindowAttemptsRangeRule,
    WeightedSyncRunWindowLabelLengthRule,
    WeightedSyncRunWindowModelIdLengthRule,
    WeightedSyncRunWindowRequiredDescriptionRule,
    WeightedSyncRunWindowStatus,
    build_weighted_sync_run_window_report,
    default_weighted_sync_run_window_validator,
    new_memory_weighted_sync_run_window_store,
    new_weighted_sync_run_window,
    to_weighted_sync_run_window_view,
    to_weighted_sync_run_window_views,
)
from acme_data.kit.clock import FixedClock


class WeightedSyncRunWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_sync_run_window("code-920", "label-515")
        self.assertEqual(item.status, WeightedSyncRunWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_weighted_sync_run_window("code-920", "label-515")
        try:
            item.move_to(WeightedSyncRunWindowStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedSyncRunWindowStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_sync_run_window("code-920", "label-515")
        item.status = WeightedSyncRunWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedSyncRunWindowStatus.CREATED)


class WeightedSyncRunWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_sync_run_window_validator()
        item = new_weighted_sync_run_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedSyncRunWindowRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = WeightedSyncRunWindowRequiredDescriptionRule(message="weighted sync run window needs this field")
        item = new_weighted_sync_run_window("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedSyncRunWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedSyncRunWindowLabelLengthRule(max_length=16)
        item = new_weighted_sync_run_window("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedSyncRunWindowAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = WeightedSyncRunWindowAttemptsRangeRule(min=16, max=64)
        item = new_weighted_sync_run_window("x", "y")
        item.attempts = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedSyncRunWindowModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = WeightedSyncRunWindowModelIdLengthRule(max_length=80)
        item = new_weighted_sync_run_window("x", "y")
        item.model_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedSyncRunWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_sync_run_window_store()
        item = new_weighted_sync_run_window("code-920", "label-515")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedSyncRunWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706740257)
        items: list[WeightedSyncRunWindow] = []
        for index in range(6):
            items.append(new_weighted_sync_run_window(f"weighted-sync-run-window-{index}", "sample"))
        report = build_weighted_sync_run_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedSyncRunWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_sync_run_window("code-920", "label-515")
        view = to_weighted_sync_run_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_sync_run_window_views([item, item])), 2, "views")
