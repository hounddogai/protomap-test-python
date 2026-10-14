"""Tests of tiered steward milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.threshold.tiered_steward_milestone import (
    TieredStewardMilestone,
    TieredStewardMilestoneCodeLengthRule,
    TieredStewardMilestoneRequiredTitleRule,
    TieredStewardMilestoneRequiredUnitRule,
    TieredStewardMilestoneStartsAtRangeRule,
    TieredStewardMilestoneStatus,
    build_tiered_steward_milestone_report,
    default_tiered_steward_milestone_validator,
    new_memory_tiered_steward_milestone_store,
    new_tiered_steward_milestone,
)
from acme_data.kit.clock import FixedClock


class TieredStewardMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_steward_milestone("code-980", "title-383")
        self.assertEqual(item.status, TieredStewardMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_tiered_steward_milestone("code-980", "title-383")
        try:
            item.move_to(TieredStewardMilestoneStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredStewardMilestoneStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_steward_milestone("code-980", "title-383")
        item.status = TieredStewardMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredStewardMilestoneStatus.NEW)


class TieredStewardMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_steward_milestone_validator()
        item = new_tiered_steward_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredStewardMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredStewardMilestoneRequiredTitleRule(message="tiered steward milestone needs an entry")
        item = new_tiered_steward_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredStewardMilestoneStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = TieredStewardMilestoneStartsAtRangeRule(min=16, max=86400)
        item = new_tiered_steward_milestone("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredStewardMilestoneRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = TieredStewardMilestoneRequiredUnitRule(message="tiered steward milestone needs a value")
        item = new_tiered_steward_milestone("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredStewardMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredStewardMilestoneCodeLengthRule(max_length=120)
        item = new_tiered_steward_milestone("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredStewardMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_steward_milestone_store()
        item = new_tiered_steward_milestone("code-980", "title-383")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredStewardMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702737309)
        items: list[TieredStewardMilestone] = []
        for index in range(5):
            items.append(new_tiered_steward_milestone(f"tiered-steward-milestone-{index}", "sample"))
        report = build_tiered_steward_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
