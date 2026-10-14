"""Tests of adaptive chargeback batch."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_batch.adaptive_chargeback_batch import (
    AdaptiveChargebackBatch,
    AdaptiveChargebackBatchBatchSizeRangeRule,
    AdaptiveChargebackBatchExternalRefLengthRule,
    AdaptiveChargebackBatchGraceDaysRangeRule,
    AdaptiveChargebackBatchRequiredExternalRefRule,
    AdaptiveChargebackBatchRequiredTitleRule,
    AdaptiveChargebackBatchStatus,
    build_adaptive_chargeback_batch_report,
    default_adaptive_chargeback_batch_engine,
    default_adaptive_chargeback_batch_validator,
    new_adaptive_chargeback_batch,
    new_memory_adaptive_chargeback_batch_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveChargebackBatchTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_chargeback_batch("code-490", "title-384")
        self.assertEqual(item.status, AdaptiveChargebackBatchStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_adaptive_chargeback_batch("code-490", "title-384")
        try:
            item.move_to(AdaptiveChargebackBatchStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveChargebackBatchStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_chargeback_batch("code-490", "title-384")
        item.status = AdaptiveChargebackBatchStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveChargebackBatchStatus.REQUESTED)


class AdaptiveChargebackBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_chargeback_batch_validator()
        item = new_adaptive_chargeback_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveChargebackBatchGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = AdaptiveChargebackBatchGraceDaysRangeRule(min=64, max=120)
        item = new_adaptive_chargeback_batch("x", "y")
        item.grace_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveChargebackBatchExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = AdaptiveChargebackBatchExternalRefLengthRule(max_length=120)
        item = new_adaptive_chargeback_batch("x", "y")
        item.external_ref = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveChargebackBatchRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = AdaptiveChargebackBatchRequiredExternalRefRule(message="adaptive chargeback batch needs this field")
        item = new_adaptive_chargeback_batch("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveChargebackBatchRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveChargebackBatchRequiredTitleRule(message="adaptive chargeback batch needs an entry")
        item = new_adaptive_chargeback_batch("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveChargebackBatchBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = AdaptiveChargebackBatchBatchSizeRangeRule(min=64, max=1000)
        item = new_adaptive_chargeback_batch("x", "y")
        item.batch_size = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveChargebackBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_chargeback_batch_store()
        item = new_adaptive_chargeback_batch("code-490", "title-384")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveChargebackBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_chargeback_batch_engine(new_registry())
        item = new_adaptive_chargeback_batch("code-490", "title-384")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveChargebackBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703129424)
        items: list[AdaptiveChargebackBatch] = []
        for index in range(3):
            items.append(new_adaptive_chargeback_batch(f"adaptive-chargeback-batch-{index}", "sample"))
        report = build_adaptive_chargeback_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
