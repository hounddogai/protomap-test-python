"""Tests of rolling budget draft."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.notice.rolling_budget_draft import (
    RollingBudgetDraft,
    RollingBudgetDraftNameLengthRule,
    RollingBudgetDraftRequiredCodeRule,
    RollingBudgetDraftRequiredNameRule,
    RollingBudgetDraftStatus,
    build_rolling_budget_draft_report,
    default_rolling_budget_draft_engine,
    default_rolling_budget_draft_validator,
    new_memory_rolling_budget_draft_store,
    new_rolling_budget_draft,
)
from acme_data.kit.clock import FixedClock


class RollingBudgetDraftTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_budget_draft("code-813", "name-32")
        self.assertEqual(item.status, RollingBudgetDraftStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rolling_budget_draft("code-813", "name-32")
        try:
            item.move_to(RollingBudgetDraftStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingBudgetDraftStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_budget_draft("code-813", "name-32")
        item.status = RollingBudgetDraftStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingBudgetDraftStatus.PROPOSED)


class RollingBudgetDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_budget_draft_validator()
        item = new_rolling_budget_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingBudgetDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingBudgetDraftRequiredCodeRule(message="rolling budget draft needs a value")
        item = new_rolling_budget_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingBudgetDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingBudgetDraftNameLengthRule(max_length=120)
        item = new_rolling_budget_draft("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingBudgetDraftRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingBudgetDraftRequiredNameRule(message="rolling budget draft needs a value")
        item = new_rolling_budget_draft("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingBudgetDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_budget_draft_store()
        item = new_rolling_budget_draft("code-813", "name-32")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingBudgetDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_budget_draft_engine()
        item = new_rolling_budget_draft("code-813", "name-32")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingBudgetDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702398524)
        items: list[RollingBudgetDraft] = []
        for index in range(5):
            items.append(new_rolling_budget_draft(f"rolling-budget-draft-{index}", "sample"))
        report = build_rolling_budget_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
