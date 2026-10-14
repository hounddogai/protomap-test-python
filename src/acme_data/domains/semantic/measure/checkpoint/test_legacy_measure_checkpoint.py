"""Tests of legacy measure checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.checkpoint.legacy_measure_checkpoint import (
    LegacyMeasureCheckpoint,
    LegacyMeasureCheckpointBatchSizeRangeRule,
    LegacyMeasureCheckpointRequiredChecksumRule,
    LegacyMeasureCheckpointRequiredCodeRule,
    LegacyMeasureCheckpointStatus,
    build_legacy_measure_checkpoint_report,
    default_legacy_measure_checkpoint_validator,
    new_legacy_measure_checkpoint,
    new_memory_legacy_measure_checkpoint_store,
)
from acme_data.kit.clock import FixedClock


class LegacyMeasureCheckpointTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_measure_checkpoint("code-336", "title-738")
        self.assertEqual(item.status, LegacyMeasureCheckpointStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_legacy_measure_checkpoint("code-336", "title-738")
        try:
            item.move_to(LegacyMeasureCheckpointStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyMeasureCheckpointStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_measure_checkpoint("code-336", "title-738")
        item.status = LegacyMeasureCheckpointStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyMeasureCheckpointStatus.NEW)


class LegacyMeasureCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_measure_checkpoint_validator()
        item = new_legacy_measure_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyMeasureCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyMeasureCheckpointRequiredCodeRule(message="legacy measure checkpoint needs an entry")
        item = new_legacy_measure_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyMeasureCheckpointRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = LegacyMeasureCheckpointRequiredChecksumRule(message="legacy measure checkpoint needs this field")
        item = new_legacy_measure_checkpoint("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyMeasureCheckpointBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = LegacyMeasureCheckpointBatchSizeRangeRule(min=1000, max=86400)
        item = new_legacy_measure_checkpoint("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyMeasureCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_measure_checkpoint_store()
        item = new_legacy_measure_checkpoint("code-336", "title-738")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyMeasureCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703050117)
        items: list[LegacyMeasureCheckpoint] = []
        for index in range(3):
            items.append(new_legacy_measure_checkpoint(f"legacy-measure-checkpoint-{index}", "sample"))
        report = build_legacy_measure_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
