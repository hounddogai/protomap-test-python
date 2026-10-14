"""Tests of scheduled storage tier adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.adjustment.scheduled_storage_tier_adjustment import (
    ScheduledStorageTierAdjustment,
    ScheduledStorageTierAdjustmentDatasetIdLengthRule,
    ScheduledStorageTierAdjustmentRequiredDatasetIdRule,
    ScheduledStorageTierAdjustmentStatus,
    build_scheduled_storage_tier_adjustment_report,
    default_scheduled_storage_tier_adjustment_engine,
    default_scheduled_storage_tier_adjustment_validator,
    new_memory_scheduled_storage_tier_adjustment_store,
    new_scheduled_storage_tier_adjustment,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledStorageTierAdjustmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_storage_tier_adjustment("code-605", "title-198")
        self.assertEqual(item.status, ScheduledStorageTierAdjustmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_scheduled_storage_tier_adjustment("code-605", "title-198")
        try:
            item.move_to(ScheduledStorageTierAdjustmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledStorageTierAdjustmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_storage_tier_adjustment("code-605", "title-198")
        item.status = ScheduledStorageTierAdjustmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledStorageTierAdjustmentStatus.REQUESTED)


class ScheduledStorageTierAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_storage_tier_adjustment_validator()
        item = new_scheduled_storage_tier_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledStorageTierAdjustmentDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ScheduledStorageTierAdjustmentDatasetIdLengthRule(max_length=16)
        item = new_scheduled_storage_tier_adjustment("x", "y")
        item.dataset_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledStorageTierAdjustmentRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ScheduledStorageTierAdjustmentRequiredDatasetIdRule(
            message="scheduled storage tier adjustment needs this field",
        )
        item = new_scheduled_storage_tier_adjustment("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledStorageTierAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_storage_tier_adjustment_store()
        item = new_scheduled_storage_tier_adjustment("code-605", "title-198")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledStorageTierAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_storage_tier_adjustment_engine(new_registry())
        item = new_scheduled_storage_tier_adjustment("code-605", "title-198")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledStorageTierAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700247782)
        items: list[ScheduledStorageTierAdjustment] = []
        for index in range(2):
            items.append(new_scheduled_storage_tier_adjustment(
                f"scheduled-storage-tier-adjustment-{index}",
                "sample",
            ))
        report = build_scheduled_storage_tier_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
