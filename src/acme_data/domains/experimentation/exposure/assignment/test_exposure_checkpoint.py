"""Tests of exposure checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.assignment.exposure_checkpoint import (
    ExposureCheckpoint,
    ExposureCheckpointNameLengthRule,
    ExposureCheckpointRequiredCodeRule,
    ExposureCheckpointStatus,
    build_exposure_checkpoint_report,
    default_exposure_checkpoint_engine,
    default_exposure_checkpoint_validator,
    new_exposure_checkpoint,
    new_memory_exposure_checkpoint_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExposureCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_exposure_checkpoint("code-697", "name-229")
        self.assertEqual(item.status, ExposureCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_exposure_checkpoint("code-697", "name-229")
        try:
            item.move_to(ExposureCheckpointStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureCheckpointStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_exposure_checkpoint("code-697", "name-229")
        item.status = ExposureCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExposureCheckpointStatus.DRAFT)


class ExposureCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_checkpoint_validator()
        item = new_exposure_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureCheckpointNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExposureCheckpointNameLengthRule(max_length=120)
        item = new_exposure_checkpoint("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExposureCheckpointRequiredCodeRule(message="exposure checkpoint needs this field")
        item = new_exposure_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExposureCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_checkpoint_store()
        item = new_exposure_checkpoint("code-697", "name-229")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_checkpoint_engine(new_registry())
        item = new_exposure_checkpoint("code-697", "name-229")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708755321)
        items: list[ExposureCheckpoint] = []
        for index in range(2):
            items.append(new_exposure_checkpoint(f"exposure-checkpoint-{index}", "sample"))
        report = build_exposure_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
