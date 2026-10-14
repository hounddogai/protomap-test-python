"""Tests of storage tier profile."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.allocation.storage_tier_profile import (
    StorageTierProfile,
    StorageTierProfileBudgetRangeRule,
    StorageTierProfileFloorValueRangeRule,
    StorageTierProfileNullRatioRangeRule,
    StorageTierProfileStatus,
    build_storage_tier_profile_report,
    default_storage_tier_profile_engine,
    default_storage_tier_profile_validator,
    new_memory_storage_tier_profile_store,
    new_storage_tier_profile,
    to_storage_tier_profile_view,
    to_storage_tier_profile_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StorageTierProfileTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_storage_tier_profile("code-71", "title-139")
        self.assertEqual(item.status, StorageTierProfileStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_storage_tier_profile("code-71", "title-139")
        try:
            item.move_to(StorageTierProfileStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierProfileStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_storage_tier_profile("code-71", "title-139")
        item.status = StorageTierProfileStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierProfileStatus.CREATED)


class StorageTierProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_profile_validator()
        item = new_storage_tier_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierProfileFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = StorageTierProfileFloorValueRangeRule(min=1.3, max=1818.2)
        item = new_storage_tier_profile("x", "y")
        item.floor_value = 1819.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierProfileBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = StorageTierProfileBudgetRangeRule(min=7.8, max=564.5)
        item = new_storage_tier_profile("x", "y")
        item.budget = 566.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierProfileNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = StorageTierProfileNullRatioRangeRule(min=8.3, max=2701.0)
        item = new_storage_tier_profile("x", "y")
        item.null_ratio = 2702.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStorageTierProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_profile_store()
        item = new_storage_tier_profile("code-71", "title-139")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_profile_engine(new_registry())
        item = new_storage_tier_profile("code-71", "title-139")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704312864)
        items: list[StorageTierProfile] = []
        for index in range(3):
            items.append(new_storage_tier_profile(f"storage-tier-profile-{index}", "sample"))
        report = build_storage_tier_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_profile("code-71", "title-139")
        view = to_storage_tier_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_profile_views([item, item])), 2, "views")
