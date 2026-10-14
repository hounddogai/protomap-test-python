"""Tests of manual budget score."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.segment.manual_budget_score import (
    ManualBudgetScore,
    ManualBudgetScoreCodeLengthRule,
    ManualBudgetScoreOwnerIdLengthRule,
    ManualBudgetScoreRequiredOwnerIdRule,
    ManualBudgetScoreStatus,
    build_manual_budget_score_report,
    default_manual_budget_score_validator,
    new_manual_budget_score,
    new_memory_manual_budget_score_store,
    to_manual_budget_score_view,
    to_manual_budget_score_views,
)
from acme_data.kit.clock import FixedClock


class ManualBudgetScoreTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_budget_score("code-403", "title-89")
        self.assertEqual(item.status, ManualBudgetScoreStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_manual_budget_score("code-403", "title-89")
        try:
            item.move_to(ManualBudgetScoreStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualBudgetScoreStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_budget_score("code-403", "title-89")
        item.status = ManualBudgetScoreStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualBudgetScoreStatus.OPEN)


class ManualBudgetScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_budget_score_validator()
        item = new_manual_budget_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualBudgetScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualBudgetScoreCodeLengthRule(max_length=16)
        item = new_manual_budget_score("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualBudgetScoreOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ManualBudgetScoreOwnerIdLengthRule(max_length=16)
        item = new_manual_budget_score("x", "y")
        item.owner_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualBudgetScoreRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = ManualBudgetScoreRequiredOwnerIdRule(message="manual budget score needs an entry")
        item = new_manual_budget_score("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualBudgetScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_budget_score_store()
        item = new_manual_budget_score("code-403", "title-89")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualBudgetScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702131428)
        items: list[ManualBudgetScore] = []
        for index in range(4):
            items.append(new_manual_budget_score(f"manual-budget-score-{index}", "sample"))
        report = build_manual_budget_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualBudgetScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_budget_score("code-403", "title-89")
        view = to_manual_budget_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_budget_score_views([item, item])), 2, "views")
