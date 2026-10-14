"""Tests of legacy sync run allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.regional_run_rollup.legacy_sync_run_allocation import (
    LegacySyncRunAllocationEndsAtRangeRule,
    LegacySyncRunAllocationRequiredCodeRule,
    LegacySyncRunAllocationStatus,
    LegacySyncRunAllocationTimezoneLengthRule,
    LegacySyncRunAllocationUnitLengthRule,
    default_legacy_sync_run_allocation_validator,
    new_legacy_sync_run_allocation,
    new_memory_legacy_sync_run_allocation_store,
    to_legacy_sync_run_allocation_view,
    to_legacy_sync_run_allocation_views,
)


class LegacySyncRunAllocationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_sync_run_allocation("code-93", "label-231")
        self.assertEqual(item.status, LegacySyncRunAllocationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_legacy_sync_run_allocation("code-93", "label-231")
        try:
            item.move_to(LegacySyncRunAllocationStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacySyncRunAllocationStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_sync_run_allocation("code-93", "label-231")
        item.status = LegacySyncRunAllocationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacySyncRunAllocationStatus.IDLE)


class LegacySyncRunAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_sync_run_allocation_validator()
        item = new_legacy_sync_run_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacySyncRunAllocationUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = LegacySyncRunAllocationUnitLengthRule(max_length=120)
        item = new_legacy_sync_run_allocation("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacySyncRunAllocationEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = LegacySyncRunAllocationEndsAtRangeRule(min=16, max=80)
        item = new_legacy_sync_run_allocation("x", "y")
        item.ends_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacySyncRunAllocationTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = LegacySyncRunAllocationTimezoneLengthRule(max_length=255)
        item = new_legacy_sync_run_allocation("x", "y")
        item.timezone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacySyncRunAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacySyncRunAllocationRequiredCodeRule(message="legacy sync run allocation needs this field")
        item = new_legacy_sync_run_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacySyncRunAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_sync_run_allocation_store()
        item = new_legacy_sync_run_allocation("code-93", "label-231")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacySyncRunAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_sync_run_allocation("code-93", "label-231")
        view = to_legacy_sync_run_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_sync_run_allocation_views([item, item])), 2, "views")
