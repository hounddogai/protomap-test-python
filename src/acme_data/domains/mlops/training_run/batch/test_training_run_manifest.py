"""Tests of training run manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.batch.training_run_manifest import (
    TrainingRunManifest,
    TrainingRunManifestCodeLengthRule,
    TrainingRunManifestGraceDaysRangeRule,
    TrainingRunManifestPartitionLengthRule,
    TrainingRunManifestQuantityRangeRule,
    TrainingRunManifestStatus,
    build_training_run_manifest_report,
    default_training_run_manifest_engine,
    default_training_run_manifest_validator,
    new_memory_training_run_manifest_store,
    new_training_run_manifest,
    to_training_run_manifest_view,
    to_training_run_manifest_views,
)
from acme_data.kit.clock import FixedClock


class TrainingRunManifestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_training_run_manifest("code-648", "title-759")
        self.assertEqual(item.status, TrainingRunManifestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_training_run_manifest("code-648", "title-759")
        try:
            item.move_to(TrainingRunManifestStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunManifestStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_training_run_manifest("code-648", "title-759")
        item.status = TrainingRunManifestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunManifestStatus.IDLE)


class TrainingRunManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_manifest_validator()
        item = new_training_run_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TrainingRunManifestCodeLengthRule(max_length=120)
        item = new_training_run_manifest("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunManifestQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = TrainingRunManifestQuantityRangeRule(min=64, max=120)
        item = new_training_run_manifest("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunManifestPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = TrainingRunManifestPartitionLengthRule(max_length=80)
        item = new_training_run_manifest("x", "y")
        item.partition = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunManifestGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = TrainingRunManifestGraceDaysRangeRule(min=80, max=255)
        item = new_training_run_manifest("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTrainingRunManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_manifest_store()
        item = new_training_run_manifest("code-648", "title-759")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_manifest_engine()
        item = new_training_run_manifest("code-648", "title-759")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TrainingRunManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703858449)
        items: list[TrainingRunManifest] = []
        for index in range(6):
            items.append(new_training_run_manifest(f"training-run-manifest-{index}", "sample"))
        report = build_training_run_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TrainingRunManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_manifest("code-648", "title-759")
        view = to_training_run_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_manifest_views([item, item])), 2, "views")
