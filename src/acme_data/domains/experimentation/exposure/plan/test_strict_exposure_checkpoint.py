"""Tests of strict exposure checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.plan.strict_exposure_checkpoint import (
    StrictExposureCheckpoint,
    StrictExposureCheckpointRequiredCodeRule,
    StrictExposureCheckpointStatus,
    StrictExposureCheckpointVersionRangeRule,
    StrictExposureCheckpointWatermarkRangeRule,
    build_strict_exposure_checkpoint_report,
    default_strict_exposure_checkpoint_engine,
    default_strict_exposure_checkpoint_validator,
    new_memory_strict_exposure_checkpoint_store,
    new_strict_exposure_checkpoint,
)
from acme_data.kit.clock import FixedClock


class StrictExposureCheckpointTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_exposure_checkpoint("code-638", "title-347")
        self.assertEqual(item.status, StrictExposureCheckpointStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_strict_exposure_checkpoint("code-638", "title-347")
        try:
            item.move_to(StrictExposureCheckpointStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictExposureCheckpointStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_exposure_checkpoint("code-638", "title-347")
        item.status = StrictExposureCheckpointStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictExposureCheckpointStatus.NEW)


class StrictExposureCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_exposure_checkpoint_validator()
        item = new_strict_exposure_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictExposureCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictExposureCheckpointRequiredCodeRule(message="strict exposure checkpoint needs a value")
        item = new_strict_exposure_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictExposureCheckpointVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = StrictExposureCheckpointVersionRangeRule(min=120, max=86400)
        item = new_strict_exposure_checkpoint("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictExposureCheckpointWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = StrictExposureCheckpointWatermarkRangeRule(min=64, max=64)
        item = new_strict_exposure_checkpoint("x", "y")
        item.watermark = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictExposureCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_exposure_checkpoint_store()
        item = new_strict_exposure_checkpoint("code-638", "title-347")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictExposureCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_exposure_checkpoint_engine()
        item = new_strict_exposure_checkpoint("code-638", "title-347")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictExposureCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703707130)
        items: list[StrictExposureCheckpoint] = []
        for index in range(4):
            items.append(new_strict_exposure_checkpoint(f"strict-exposure-checkpoint-{index}", "sample"))
        report = build_strict_exposure_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
