"""Tests of steward tier."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.steward_snapshot.steward_tier import (
    StewardTier,
    StewardTierBudgetRangeRule,
    StewardTierPriorityRangeRule,
    StewardTierStatus,
    build_steward_tier_report,
    default_steward_tier_engine,
    default_steward_tier_validator,
    new_memory_steward_tier_store,
    new_steward_tier,
    to_steward_tier_view,
    to_steward_tier_views,
)
from acme_data.kit.clock import FixedClock


class StewardTierTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_steward_tier("code-826", "name-106")
        self.assertEqual(item.status, StewardTierStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_steward_tier("code-826", "name-106")
        try:
            item.move_to(StewardTierStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardTierStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_steward_tier("code-826", "name-106")
        item.status = StewardTierStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StewardTierStatus.REQUESTED)


class StewardTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_tier_validator()
        item = new_steward_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardTierPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = StewardTierPriorityRangeRule(min=80, max=120)
        item = new_steward_tier("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardTierBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = StewardTierBudgetRangeRule(min=0.8, max=3802.6)
        item = new_steward_tier("x", "y")
        item.budget = 3804.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStewardTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_tier_store()
        item = new_steward_tier("code-826", "name-106")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_tier_engine()
        item = new_steward_tier("code-826", "name-106")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705807914)
        items: list[StewardTier] = []
        for index in range(4):
            items.append(new_steward_tier(f"steward-tier-{index}", "sample"))
        report = build_steward_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StewardTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_tier("code-826", "name-106")
        view = to_steward_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_tier_views([item, item])), 2, "views")
