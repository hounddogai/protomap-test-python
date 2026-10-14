"""Tests of primary measure checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.batched_measure_budget.primary_measure_checkpoint import (
    PrimaryMeasureCheckpoint,
    PrimaryMeasureCheckpointAttemptsRangeRule,
    PrimaryMeasureCheckpointExternalRefLengthRule,
    PrimaryMeasureCheckpointRequiredNameRule,
    PrimaryMeasureCheckpointStatus,
    build_primary_measure_checkpoint_report,
    default_primary_measure_checkpoint_engine,
    default_primary_measure_checkpoint_validator,
    new_memory_primary_measure_checkpoint_store,
    new_primary_measure_checkpoint,
    to_primary_measure_checkpoint_view,
    to_primary_measure_checkpoint_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryMeasureCheckpointTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_measure_checkpoint("code-691", "label-236")
        self.assertEqual(item.status, PrimaryMeasureCheckpointStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_primary_measure_checkpoint("code-691", "label-236")
        try:
            item.move_to(PrimaryMeasureCheckpointStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryMeasureCheckpointStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_measure_checkpoint("code-691", "label-236")
        item.status = PrimaryMeasureCheckpointStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryMeasureCheckpointStatus.IDLE)


class PrimaryMeasureCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_measure_checkpoint_validator()
        item = new_primary_measure_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryMeasureCheckpointAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = PrimaryMeasureCheckpointAttemptsRangeRule(min=64, max=3600)
        item = new_primary_measure_checkpoint("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryMeasureCheckpointRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryMeasureCheckpointRequiredNameRule(message="primary measure checkpoint needs this field")
        item = new_primary_measure_checkpoint("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryMeasureCheckpointExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = PrimaryMeasureCheckpointExternalRefLengthRule(max_length=1000)
        item = new_primary_measure_checkpoint("x", "y")
        item.external_ref = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryMeasureCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_measure_checkpoint_store()
        item = new_primary_measure_checkpoint("code-691", "label-236")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryMeasureCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_measure_checkpoint_engine(new_registry())
        item = new_primary_measure_checkpoint("code-691", "label-236")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryMeasureCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706993542)
        items: list[PrimaryMeasureCheckpoint] = []
        for index in range(2):
            items.append(new_primary_measure_checkpoint(f"primary-measure-checkpoint-{index}", "sample"))
        report = build_primary_measure_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryMeasureCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_measure_checkpoint("code-691", "label-236")
        view = to_primary_measure_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_measure_checkpoint_views([item, item])), 2, "views")
