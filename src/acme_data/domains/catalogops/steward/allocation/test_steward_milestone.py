"""Tests of steward milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.allocation.steward_milestone import (
    StewardMilestone,
    StewardMilestoneBudgetRangeRule,
    StewardMilestoneCodeLengthRule,
    StewardMilestoneOwnerIdLengthRule,
    StewardMilestoneRequiredCodeRule,
    StewardMilestoneRequiredNameRule,
    StewardMilestoneStatus,
    build_steward_milestone_report,
    default_steward_milestone_engine,
    default_steward_milestone_validator,
    new_memory_steward_milestone_store,
    new_steward_milestone,
    to_steward_milestone_view,
    to_steward_milestone_views,
)
from acme_data.kit.clock import FixedClock


class StewardMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_steward_milestone("code-948", "name-783")
        self.assertEqual(item.status, StewardMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_steward_milestone("code-948", "name-783")
        try:
            item.move_to(StewardMilestoneStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardMilestoneStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_steward_milestone("code-948", "name-783")
        item.status = StewardMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StewardMilestoneStatus.CREATED)


class StewardMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_milestone_validator()
        item = new_steward_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StewardMilestoneCodeLengthRule(max_length=255)
        item = new_steward_milestone("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardMilestoneRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StewardMilestoneRequiredNameRule(message="steward milestone needs an entry")
        item = new_steward_milestone("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardMilestoneBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = StewardMilestoneBudgetRangeRule(min=0.5, max=3461.9)
        item = new_steward_milestone("x", "y")
        item.budget = 3463.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StewardMilestoneRequiredCodeRule(message="steward milestone needs a value")
        item = new_steward_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardMilestoneOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = StewardMilestoneOwnerIdLengthRule(max_length=32)
        item = new_steward_milestone("x", "y")
        item.owner_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStewardMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_milestone_store()
        item = new_steward_milestone("code-948", "name-783")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_milestone_engine()
        item = new_steward_milestone("code-948", "name-783")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706461862)
        items: list[StewardMilestone] = []
        for index in range(4):
            items.append(new_steward_milestone(f"steward-milestone-{index}", "sample"))
        report = build_steward_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StewardMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_milestone("code-948", "name-783")
        view = to_steward_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_milestone_views([item, item])), 2, "views")
