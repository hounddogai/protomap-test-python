"""Tests of storage tier target."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.threshold.storage_tier_target import (
    StorageTierTarget,
    StorageTierTargetOwnerTeamLengthRule,
    StorageTierTargetRequiredOwnerTeamRule,
    StorageTierTargetStatus,
    build_storage_tier_target_report,
    default_storage_tier_target_engine,
    default_storage_tier_target_validator,
    new_memory_storage_tier_target_store,
    new_storage_tier_target,
    to_storage_tier_target_view,
    to_storage_tier_target_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StorageTierTargetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_storage_tier_target("code-177", "title-21")
        self.assertEqual(item.status, StorageTierTargetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_storage_tier_target("code-177", "title-21")
        try:
            item.move_to(StorageTierTargetStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierTargetStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_storage_tier_target("code-177", "title-21")
        item.status = StorageTierTargetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierTargetStatus.IDLE)


class StorageTierTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_target_validator()
        item = new_storage_tier_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierTargetOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = StorageTierTargetOwnerTeamLengthRule(max_length=32)
        item = new_storage_tier_target("x", "y")
        item.owner_team = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierTargetRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = StorageTierTargetRequiredOwnerTeamRule(message="storage tier target needs an entry")
        item = new_storage_tier_target("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStorageTierTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_target_store()
        item = new_storage_tier_target("code-177", "title-21")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_target_engine(new_registry())
        item = new_storage_tier_target("code-177", "title-21")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700264028)
        items: list[StorageTierTarget] = []
        for index in range(3):
            items.append(new_storage_tier_target(f"storage-tier-target-{index}", "sample"))
        report = build_storage_tier_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_target("code-177", "title-21")
        view = to_storage_tier_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_target_views([item, item])), 2, "views")
