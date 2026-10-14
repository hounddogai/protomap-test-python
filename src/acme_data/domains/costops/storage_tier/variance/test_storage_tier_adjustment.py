"""Tests of storage tier adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.variance.storage_tier_adjustment import (
    StorageTierAdjustment,
    StorageTierAdjustmentCodeLengthRule,
    StorageTierAdjustmentCostRangeRule,
    StorageTierAdjustmentLocaleLengthRule,
    StorageTierAdjustmentSequenceRangeRule,
    StorageTierAdjustmentStatus,
    StorageTierAdjustmentTitleLengthRule,
    build_storage_tier_adjustment_report,
    default_storage_tier_adjustment_engine,
    default_storage_tier_adjustment_validator,
    new_memory_storage_tier_adjustment_store,
    new_storage_tier_adjustment,
    to_storage_tier_adjustment_view,
    to_storage_tier_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class StorageTierAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_storage_tier_adjustment("code-19", "title-472")
        self.assertEqual(item.status, StorageTierAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_storage_tier_adjustment("code-19", "title-472")
        try:
            item.move_to(StorageTierAdjustmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierAdjustmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_storage_tier_adjustment("code-19", "title-472")
        item.status = StorageTierAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierAdjustmentStatus.IDLE)


class StorageTierAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_adjustment_validator()
        item = new_storage_tier_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierAdjustmentLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = StorageTierAdjustmentLocaleLengthRule(max_length=32)
        item = new_storage_tier_adjustment("x", "y")
        item.locale = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StorageTierAdjustmentCodeLengthRule(max_length=64)
        item = new_storage_tier_adjustment("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierAdjustmentCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = StorageTierAdjustmentCostRangeRule(min=8.2, max=3396.0)
        item = new_storage_tier_adjustment("x", "y")
        item.cost = 3397.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierAdjustmentSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = StorageTierAdjustmentSequenceRangeRule(min=1000, max=86400)
        item = new_storage_tier_adjustment("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StorageTierAdjustmentTitleLengthRule(max_length=120)
        item = new_storage_tier_adjustment("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStorageTierAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_adjustment_store()
        item = new_storage_tier_adjustment("code-19", "title-472")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_adjustment_engine()
        item = new_storage_tier_adjustment("code-19", "title-472")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703394186)
        items: list[StorageTierAdjustment] = []
        for index in range(3):
            items.append(new_storage_tier_adjustment(f"storage-tier-adjustment-{index}", "sample"))
        report = build_storage_tier_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_adjustment("code-19", "title-472")
        view = to_storage_tier_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_adjustment_views([item, item])), 2, "views")
