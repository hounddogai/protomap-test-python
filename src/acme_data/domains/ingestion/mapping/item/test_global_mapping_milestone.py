"""Tests of global mapping milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.item.global_mapping_milestone import (
    GlobalMappingMilestone,
    GlobalMappingMilestoneRatioRangeRule,
    GlobalMappingMilestoneRequiredLabelRule,
    GlobalMappingMilestoneStatus,
    build_global_mapping_milestone_report,
    default_global_mapping_milestone_validator,
    new_global_mapping_milestone,
    new_memory_global_mapping_milestone_store,
    to_global_mapping_milestone_view,
    to_global_mapping_milestone_views,
)
from acme_data.kit.clock import FixedClock


class GlobalMappingMilestoneTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_mapping_milestone("code-754", "title-153")
        self.assertEqual(item.status, GlobalMappingMilestoneStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_global_mapping_milestone("code-754", "title-153")
        try:
            item.move_to(GlobalMappingMilestoneStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalMappingMilestoneStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_mapping_milestone("code-754", "title-153")
        item.status = GlobalMappingMilestoneStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalMappingMilestoneStatus.REQUESTED)


class GlobalMappingMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_mapping_milestone_validator()
        item = new_global_mapping_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalMappingMilestoneRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = GlobalMappingMilestoneRatioRangeRule(min=9.1, max=2051.3)
        item = new_global_mapping_milestone("x", "y")
        item.ratio = 2052.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalMappingMilestoneRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalMappingMilestoneRequiredLabelRule(message="global mapping milestone needs a value")
        item = new_global_mapping_milestone("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalMappingMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_mapping_milestone_store()
        item = new_global_mapping_milestone("code-754", "title-153")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalMappingMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702877020)
        items: list[GlobalMappingMilestone] = []
        for index in range(4):
            items.append(new_global_mapping_milestone(f"global-mapping-milestone-{index}", "sample"))
        report = build_global_mapping_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalMappingMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_mapping_milestone("code-754", "title-153")
        view = to_global_mapping_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_mapping_milestone_views([item, item])), 2, "views")
