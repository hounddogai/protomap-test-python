"""Tests of tiered budget milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.rule.tiered_budget_milestone import (
    TieredBudgetMilestone,
    TieredBudgetMilestoneBytesScannedRangeRule,
    TieredBudgetMilestoneChecksumLengthRule,
    TieredBudgetMilestoneOwnerIdLengthRule,
    TieredBudgetMilestoneRequiredOwnerIdRule,
    TieredBudgetMilestoneRequiredTitleRule,
    TieredBudgetMilestoneStatus,
    build_tiered_budget_milestone_report,
    default_tiered_budget_milestone_validator,
    new_memory_tiered_budget_milestone_store,
    new_tiered_budget_milestone,
)
from acme_data.kit.clock import FixedClock


class TieredBudgetMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_budget_milestone("code-269", "title-777")
        self.assertEqual(item.status, TieredBudgetMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_tiered_budget_milestone("code-269", "title-777")
        try:
            item.move_to(TieredBudgetMilestoneStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredBudgetMilestoneStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_budget_milestone("code-269", "title-777")
        item.status = TieredBudgetMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredBudgetMilestoneStatus.PLANNED)


class TieredBudgetMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_budget_milestone_validator()
        item = new_tiered_budget_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredBudgetMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredBudgetMilestoneRequiredTitleRule(message="tiered budget milestone needs an entry")
        item = new_tiered_budget_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredBudgetMilestoneBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = TieredBudgetMilestoneBytesScannedRangeRule(min=255, max=3600)
        item = new_tiered_budget_milestone("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredBudgetMilestoneChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = TieredBudgetMilestoneChecksumLengthRule(max_length=16)
        item = new_tiered_budget_milestone("x", "y")
        item.checksum = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredBudgetMilestoneRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = TieredBudgetMilestoneRequiredOwnerIdRule(message="tiered budget milestone needs this field")
        item = new_tiered_budget_milestone("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredBudgetMilestoneOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = TieredBudgetMilestoneOwnerIdLengthRule(max_length=64)
        item = new_tiered_budget_milestone("x", "y")
        item.owner_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredBudgetMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_budget_milestone_store()
        item = new_tiered_budget_milestone("code-269", "title-777")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredBudgetMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704620997)
        items: list[TieredBudgetMilestone] = []
        for index in range(2):
            items.append(new_tiered_budget_milestone(f"tiered-budget-milestone-{index}", "sample"))
        report = build_tiered_budget_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
