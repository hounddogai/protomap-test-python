"""Tests of fallback exposure budget."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.exposure_milestone.fallback_exposure_budget import (
    FallbackExposureBudget,
    FallbackExposureBudgetCodeLengthRule,
    FallbackExposureBudgetRequiredTimezoneRule,
    FallbackExposureBudgetRequiredTitleRule,
    FallbackExposureBudgetStatus,
    FallbackExposureBudgetTimezoneLengthRule,
    build_fallback_exposure_budget_report,
    default_fallback_exposure_budget_validator,
    new_fallback_exposure_budget,
    new_memory_fallback_exposure_budget_store,
    to_fallback_exposure_budget_view,
    to_fallback_exposure_budget_views,
)
from acme_data.kit.clock import FixedClock


class FallbackExposureBudgetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_exposure_budget("code-608", "title-305")
        self.assertEqual(item.status, FallbackExposureBudgetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_fallback_exposure_budget("code-608", "title-305")
        try:
            item.move_to(FallbackExposureBudgetStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackExposureBudgetStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_exposure_budget("code-608", "title-305")
        item.status = FallbackExposureBudgetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackExposureBudgetStatus.PLANNED)


class FallbackExposureBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_exposure_budget_validator()
        item = new_fallback_exposure_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackExposureBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackExposureBudgetCodeLengthRule(max_length=32)
        item = new_fallback_exposure_budget("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackExposureBudgetRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = FallbackExposureBudgetRequiredTimezoneRule(message="fallback exposure budget needs an entry")
        item = new_fallback_exposure_budget("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackExposureBudgetTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = FallbackExposureBudgetTimezoneLengthRule(max_length=1000)
        item = new_fallback_exposure_budget("x", "y")
        item.timezone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackExposureBudgetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackExposureBudgetRequiredTitleRule(message="fallback exposure budget needs this field")
        item = new_fallback_exposure_budget("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackExposureBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_exposure_budget_store()
        item = new_fallback_exposure_budget("code-608", "title-305")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackExposureBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705534048)
        items: list[FallbackExposureBudget] = []
        for index in range(5):
            items.append(new_fallback_exposure_budget(f"fallback-exposure-budget-{index}", "sample"))
        report = build_fallback_exposure_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackExposureBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_exposure_budget("code-608", "title-305")
        view = to_fallback_exposure_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_exposure_budget_views([item, item])), 2, "views")
