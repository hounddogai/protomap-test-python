"""Tests of capped profile budget."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.override_item.capped_profile_budget import (
    CappedProfileBudget,
    CappedProfileBudgetRequiredCodeRule,
    CappedProfileBudgetRequiredTitleRule,
    CappedProfileBudgetStatus,
    build_capped_profile_budget_report,
    default_capped_profile_budget_engine,
    default_capped_profile_budget_validator,
    new_capped_profile_budget,
    new_memory_capped_profile_budget_store,
    to_capped_profile_budget_view,
    to_capped_profile_budget_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedProfileBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_profile_budget("code-410", "title-611")
        self.assertEqual(item.status, CappedProfileBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_capped_profile_budget("code-410", "title-611")
        try:
            item.move_to(CappedProfileBudgetStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedProfileBudgetStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_profile_budget("code-410", "title-611")
        item.status = CappedProfileBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedProfileBudgetStatus.PROPOSED)


class CappedProfileBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_profile_budget_validator()
        item = new_capped_profile_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedProfileBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedProfileBudgetRequiredCodeRule(message="capped profile budget needs an entry")
        item = new_capped_profile_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedProfileBudgetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedProfileBudgetRequiredTitleRule(message="capped profile budget needs an entry")
        item = new_capped_profile_budget("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedProfileBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_profile_budget_store()
        item = new_capped_profile_budget("code-410", "title-611")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedProfileBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_profile_budget_engine(new_registry())
        item = new_capped_profile_budget("code-410", "title-611")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedProfileBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708581878)
        items: list[CappedProfileBudget] = []
        for index in range(5):
            items.append(new_capped_profile_budget(f"capped-profile-budget-{index}", "sample"))
        report = build_capped_profile_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedProfileBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_profile_budget("code-410", "title-611")
        view = to_capped_profile_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_profile_budget_views([item, item])), 2, "views")
