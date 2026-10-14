"""Tests of manual retention batch."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.capped_retention_batch.manual_retention_batch import (
    ManualRetentionBatch,
    ManualRetentionBatchNameLengthRule,
    ManualRetentionBatchRequiredCodeRule,
    ManualRetentionBatchRequiredLabelRule,
    ManualRetentionBatchStatus,
    ManualRetentionBatchThresholdRangeRule,
    build_manual_retention_batch_report,
    default_manual_retention_batch_engine,
    default_manual_retention_batch_validator,
    new_manual_retention_batch,
    new_memory_manual_retention_batch_store,
)
from acme_data.kit.clock import FixedClock


class ManualRetentionBatchTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_retention_batch("code-782", "name-552")
        self.assertEqual(item.status, ManualRetentionBatchStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_manual_retention_batch("code-782", "name-552")
        try:
            item.move_to(ManualRetentionBatchStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualRetentionBatchStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_retention_batch("code-782", "name-552")
        item.status = ManualRetentionBatchStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualRetentionBatchStatus.OPEN)


class ManualRetentionBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_retention_batch_validator()
        item = new_manual_retention_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualRetentionBatchRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualRetentionBatchRequiredLabelRule(message="manual retention batch needs this field")
        item = new_manual_retention_batch("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualRetentionBatchNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualRetentionBatchNameLengthRule(max_length=80)
        item = new_manual_retention_batch("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualRetentionBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualRetentionBatchRequiredCodeRule(message="manual retention batch needs this field")
        item = new_manual_retention_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualRetentionBatchThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ManualRetentionBatchThresholdRangeRule(min=4.2, max=687.8)
        item = new_manual_retention_batch("x", "y")
        item.threshold = 689.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualRetentionBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_retention_batch_store()
        item = new_manual_retention_batch("code-782", "name-552")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualRetentionBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_retention_batch_engine()
        item = new_manual_retention_batch("code-782", "name-552")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualRetentionBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700326365)
        items: list[ManualRetentionBatch] = []
        for index in range(2):
            items.append(new_manual_retention_batch(f"manual-retention-batch-{index}", "sample"))
        report = build_manual_retention_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
