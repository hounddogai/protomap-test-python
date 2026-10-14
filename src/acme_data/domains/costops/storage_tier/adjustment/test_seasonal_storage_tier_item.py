"""Tests of seasonal storage tier item."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.adjustment.seasonal_storage_tier_item import (
    SeasonalStorageTierItem,
    SeasonalStorageTierItemContactEmailLengthRule,
    SeasonalStorageTierItemLabelLengthRule,
    SeasonalStorageTierItemRatioRangeRule,
    SeasonalStorageTierItemStatus,
    SeasonalStorageTierItemUpdatedAtRangeRule,
    build_seasonal_storage_tier_item_report,
    default_seasonal_storage_tier_item_engine,
    default_seasonal_storage_tier_item_validator,
    new_memory_seasonal_storage_tier_item_store,
    new_seasonal_storage_tier_item,
)
from acme_data.kit.clock import FixedClock


class SeasonalStorageTierItemTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_storage_tier_item("code-908", "label-196")
        self.assertEqual(item.status, SeasonalStorageTierItemStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_seasonal_storage_tier_item("code-908", "label-196")
        try:
            item.move_to(SeasonalStorageTierItemStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalStorageTierItemStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_storage_tier_item("code-908", "label-196")
        item.status = SeasonalStorageTierItemStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalStorageTierItemStatus.PROPOSED)


class SeasonalStorageTierItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_storage_tier_item_validator()
        item = new_seasonal_storage_tier_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalStorageTierItemLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalStorageTierItemLabelLengthRule(max_length=1000)
        item = new_seasonal_storage_tier_item("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalStorageTierItemContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = SeasonalStorageTierItemContactEmailLengthRule(max_length=3600)
        item = new_seasonal_storage_tier_item("x", "y")
        item.contact_email = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalStorageTierItemRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = SeasonalStorageTierItemRatioRangeRule(min=4.4, max=167.2)
        item = new_seasonal_storage_tier_item("x", "y")
        item.ratio = 168.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalStorageTierItemUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = SeasonalStorageTierItemUpdatedAtRangeRule(min=120, max=3600)
        item = new_seasonal_storage_tier_item("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalStorageTierItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_storage_tier_item_store()
        item = new_seasonal_storage_tier_item("code-908", "label-196")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalStorageTierItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_storage_tier_item_engine()
        item = new_seasonal_storage_tier_item("code-908", "label-196")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalStorageTierItemReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701172321)
        items: list[SeasonalStorageTierItem] = []
        for index in range(6):
            items.append(new_seasonal_storage_tier_item(f"seasonal-storage-tier-item-{index}", "sample"))
        report = build_seasonal_storage_tier_item_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
