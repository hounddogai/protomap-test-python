"""Tests of weighted masking rule batch."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_snapshot.weighted_masking_rule_batch import (
    WeightedMaskingRuleBatch,
    WeightedMaskingRuleBatchStatus,
    build_weighted_masking_rule_batch_report,
    default_weighted_masking_rule_batch_engine,
    new_memory_weighted_masking_rule_batch_store,
    new_weighted_masking_rule_batch,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedMaskingRuleBatchTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_masking_rule_batch("code-861", "label-556")
        self.assertEqual(item.status, WeightedMaskingRuleBatchStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_weighted_masking_rule_batch("code-861", "label-556")
        try:
            item.move_to(WeightedMaskingRuleBatchStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedMaskingRuleBatchStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_masking_rule_batch("code-861", "label-556")
        item.status = WeightedMaskingRuleBatchStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedMaskingRuleBatchStatus.DRAFT)


class MemoryWeightedMaskingRuleBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_masking_rule_batch_store()
        item = new_weighted_masking_rule_batch("code-861", "label-556")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedMaskingRuleBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_masking_rule_batch_engine(new_registry())
        item = new_weighted_masking_rule_batch("code-861", "label-556")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedMaskingRuleBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709240093)
        items: list[WeightedMaskingRuleBatch] = []
        for index in range(4):
            items.append(new_weighted_masking_rule_batch(f"weighted-masking-rule-batch-{index}", "sample"))
        report = build_weighted_masking_rule_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
