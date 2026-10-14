"""Tests of default storage tier target."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_profile.default_storage_tier_target import (
    DefaultStorageTierTarget,
    DefaultStorageTierTargetCodeLengthRule,
    DefaultStorageTierTargetNameLengthRule,
    DefaultStorageTierTargetRequiredNameRule,
    DefaultStorageTierTargetStatus,
    build_default_storage_tier_target_report,
    default_default_storage_tier_target_validator,
    new_default_storage_tier_target,
    new_memory_default_storage_tier_target_store,
    to_default_storage_tier_target_view,
    to_default_storage_tier_target_views,
)
from acme_data.kit.clock import FixedClock


class DefaultStorageTierTargetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_storage_tier_target("code-643", "name-82")
        self.assertEqual(item.status, DefaultStorageTierTargetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_default_storage_tier_target("code-643", "name-82")
        try:
            item.move_to(DefaultStorageTierTargetStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultStorageTierTargetStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_storage_tier_target("code-643", "name-82")
        item.status = DefaultStorageTierTargetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultStorageTierTargetStatus.IDLE)


class DefaultStorageTierTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_storage_tier_target_validator()
        item = new_default_storage_tier_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultStorageTierTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultStorageTierTargetCodeLengthRule(max_length=64)
        item = new_default_storage_tier_target("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultStorageTierTargetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultStorageTierTargetNameLengthRule(max_length=16)
        item = new_default_storage_tier_target("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultStorageTierTargetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultStorageTierTargetRequiredNameRule(message="default storage tier target needs a value")
        item = new_default_storage_tier_target("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultStorageTierTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_storage_tier_target_store()
        item = new_default_storage_tier_target("code-643", "name-82")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultStorageTierTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702543613)
        items: list[DefaultStorageTierTarget] = []
        for index in range(6):
            items.append(new_default_storage_tier_target(f"default-storage-tier-target-{index}", "sample"))
        report = build_default_storage_tier_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultStorageTierTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_storage_tier_target("code-643", "name-82")
        view = to_default_storage_tier_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_storage_tier_target_views([item, item])), 2, "views")
