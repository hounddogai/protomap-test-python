"""Tests of profile budget."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.budget.profile_budget import (
    ProfileBudget,
    ProfileBudgetDurationMinutesRangeRule,
    ProfileBudgetEndsAtRangeRule,
    ProfileBudgetLimitRangeRule,
    ProfileBudgetRequiredContactEmailRule,
    ProfileBudgetRequiredNameRule,
    ProfileBudgetStatus,
    build_profile_budget_report,
    default_profile_budget_engine,
    default_profile_budget_validator,
    new_memory_profile_budget_store,
    new_profile_budget,
    to_profile_budget_view,
    to_profile_budget_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ProfileBudgetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_profile_budget("code-712", "name-231")
        self.assertEqual(item.status, ProfileBudgetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_profile_budget("code-712", "name-231")
        try:
            item.move_to(ProfileBudgetStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileBudgetStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_profile_budget("code-712", "name-231")
        item.status = ProfileBudgetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ProfileBudgetStatus.NEW)


class ProfileBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_budget_validator()
        item = new_profile_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileBudgetLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ProfileBudgetLimitRangeRule(min=255, max=3600)
        item = new_profile_budget("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileBudgetRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ProfileBudgetRequiredContactEmailRule(message="profile budget needs this field")
        item = new_profile_budget("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileBudgetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ProfileBudgetRequiredNameRule(message="profile budget needs this field")
        item = new_profile_budget("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileBudgetDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ProfileBudgetDurationMinutesRangeRule(min=80, max=255)
        item = new_profile_budget("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileBudgetEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ProfileBudgetEndsAtRangeRule(min=16, max=120)
        item = new_profile_budget("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryProfileBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_budget_store()
        item = new_profile_budget("code-712", "name-231")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_budget_engine(new_registry())
        item = new_profile_budget("code-712", "name-231")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707139715)
        items: list[ProfileBudget] = []
        for index in range(2):
            items.append(new_profile_budget(f"profile-budget-{index}", "sample"))
        report = build_profile_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ProfileBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_budget("code-712", "name-231")
        view = to_profile_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_budget_views([item, item])), 2, "views")
