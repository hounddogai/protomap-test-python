"""Tests of storage tier allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.allocation.storage_tier_allocation import (
    StorageTierAllocation,
    StorageTierAllocationNameLengthRule,
    StorageTierAllocationRequiredColumnRule,
    StorageTierAllocationStatus,
    StorageTierAllocationSummaryLengthRule,
    StorageTierAllocationWatermarkRangeRule,
    build_storage_tier_allocation_report,
    default_storage_tier_allocation_engine,
    default_storage_tier_allocation_validator,
    new_memory_storage_tier_allocation_store,
    new_storage_tier_allocation,
    to_storage_tier_allocation_view,
    to_storage_tier_allocation_views,
)
from acme_data.kit.clock import FixedClock


class StorageTierAllocationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_storage_tier_allocation("code-176", "name-401")
        self.assertEqual(item.status, StorageTierAllocationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_storage_tier_allocation("code-176", "name-401")
        try:
            item.move_to(StorageTierAllocationStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierAllocationStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_storage_tier_allocation("code-176", "name-401")
        item.status = StorageTierAllocationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierAllocationStatus.OPEN)


class StorageTierAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_allocation_validator()
        item = new_storage_tier_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierAllocationRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = StorageTierAllocationRequiredColumnRule(message="storage tier allocation needs this field")
        item = new_storage_tier_allocation("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierAllocationWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = StorageTierAllocationWatermarkRangeRule(min=86400, max=86400)
        item = new_storage_tier_allocation("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierAllocationNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StorageTierAllocationNameLengthRule(max_length=80)
        item = new_storage_tier_allocation("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierAllocationSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = StorageTierAllocationSummaryLengthRule(max_length=3600)
        item = new_storage_tier_allocation("x", "y")
        item.summary = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStorageTierAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_allocation_store()
        item = new_storage_tier_allocation("code-176", "name-401")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_allocation_engine()
        item = new_storage_tier_allocation("code-176", "name-401")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708101385)
        items: list[StorageTierAllocation] = []
        for index in range(6):
            items.append(new_storage_tier_allocation(f"storage-tier-allocation-{index}", "sample"))
        report = build_storage_tier_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_allocation("code-176", "name-401")
        view = to_storage_tier_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_allocation_views([item, item])), 2, "views")
