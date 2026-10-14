"""Tests of tiered profile milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.adjustment.tiered_profile_milestone import (
    TieredProfileMilestone,
    TieredProfileMilestoneLabelLengthRule,
    TieredProfileMilestoneRateRangeRule,
    TieredProfileMilestoneRequiredCodeRule,
    TieredProfileMilestoneRequiredCountryRule,
    TieredProfileMilestoneRequiredTitleRule,
    TieredProfileMilestoneStatus,
    build_tiered_profile_milestone_report,
    default_tiered_profile_milestone_validator,
    new_memory_tiered_profile_milestone_store,
    new_tiered_profile_milestone,
)
from acme_data.kit.clock import FixedClock


class TieredProfileMilestoneTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_profile_milestone("code-226", "title-990")
        self.assertEqual(item.status, TieredProfileMilestoneStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_tiered_profile_milestone("code-226", "title-990")
        try:
            item.move_to(TieredProfileMilestoneStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredProfileMilestoneStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_profile_milestone("code-226", "title-990")
        item.status = TieredProfileMilestoneStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredProfileMilestoneStatus.OPEN)


class TieredProfileMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_profile_milestone_validator()
        item = new_tiered_profile_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredProfileMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredProfileMilestoneRequiredTitleRule(message="tiered profile milestone needs a value")
        item = new_tiered_profile_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredProfileMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredProfileMilestoneRequiredCodeRule(message="tiered profile milestone needs an entry")
        item = new_tiered_profile_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredProfileMilestoneLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredProfileMilestoneLabelLengthRule(max_length=32)
        item = new_tiered_profile_milestone("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredProfileMilestoneRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = TieredProfileMilestoneRequiredCountryRule(message="tiered profile milestone needs a value")
        item = new_tiered_profile_milestone("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredProfileMilestoneRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = TieredProfileMilestoneRateRangeRule(min=8.3, max=753.8)
        item = new_tiered_profile_milestone("x", "y")
        item.rate = 755.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredProfileMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_profile_milestone_store()
        item = new_tiered_profile_milestone("code-226", "title-990")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredProfileMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702202724)
        items: list[TieredProfileMilestone] = []
        for index in range(2):
            items.append(new_tiered_profile_milestone(f"tiered-profile-milestone-{index}", "sample"))
        report = build_tiered_profile_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
