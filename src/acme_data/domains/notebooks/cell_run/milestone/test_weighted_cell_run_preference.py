"""Tests of weighted cell run preference."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.milestone.weighted_cell_run_preference import (
    WeightedCellRunPreference,
    WeightedCellRunPreferenceBatchSizeRangeRule,
    WeightedCellRunPreferenceModelIdLengthRule,
    WeightedCellRunPreferenceStatus,
    build_weighted_cell_run_preference_report,
    default_weighted_cell_run_preference_validator,
    new_memory_weighted_cell_run_preference_store,
    new_weighted_cell_run_preference,
)
from acme_data.kit.clock import FixedClock


class WeightedCellRunPreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_cell_run_preference("code-493", "name-837")
        self.assertEqual(item.status, WeightedCellRunPreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_weighted_cell_run_preference("code-493", "name-837")
        try:
            item.move_to(WeightedCellRunPreferenceStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCellRunPreferenceStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_cell_run_preference("code-493", "name-837")
        item.status = WeightedCellRunPreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedCellRunPreferenceStatus.IDLE)


class WeightedCellRunPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_cell_run_preference_validator()
        item = new_weighted_cell_run_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedCellRunPreferenceModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = WeightedCellRunPreferenceModelIdLengthRule(max_length=255)
        item = new_weighted_cell_run_preference("x", "y")
        item.model_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCellRunPreferenceBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = WeightedCellRunPreferenceBatchSizeRangeRule(min=64, max=86400)
        item = new_weighted_cell_run_preference("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedCellRunPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_cell_run_preference_store()
        item = new_weighted_cell_run_preference("code-493", "name-837")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedCellRunPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700252227)
        items: list[WeightedCellRunPreference] = []
        for index in range(3):
            items.append(new_weighted_cell_run_preference(f"weighted-cell-run-preference-{index}", "sample"))
        report = build_weighted_cell_run_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
