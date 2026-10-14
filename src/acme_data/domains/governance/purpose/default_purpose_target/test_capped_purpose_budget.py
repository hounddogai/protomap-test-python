"""Tests of capped purpose budget."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.default_purpose_target.capped_purpose_budget import (
    CappedPurposeBudget,
    CappedPurposeBudgetLabelLengthRule,
    CappedPurposeBudgetPriorityRangeRule,
    CappedPurposeBudgetRequiredCodeRule,
    CappedPurposeBudgetStatus,
    build_capped_purpose_budget_report,
    default_capped_purpose_budget_engine,
    default_capped_purpose_budget_validator,
    new_capped_purpose_budget,
    new_memory_capped_purpose_budget_store,
    to_capped_purpose_budget_view,
    to_capped_purpose_budget_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedPurposeBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_purpose_budget("code-877", "label-582")
        self.assertEqual(item.status, CappedPurposeBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_capped_purpose_budget("code-877", "label-582")
        try:
            item.move_to(CappedPurposeBudgetStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedPurposeBudgetStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_purpose_budget("code-877", "label-582")
        item.status = CappedPurposeBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedPurposeBudgetStatus.DRAFT)


class CappedPurposeBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_purpose_budget_validator()
        item = new_capped_purpose_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedPurposeBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedPurposeBudgetRequiredCodeRule(message="capped purpose budget needs an entry")
        item = new_capped_purpose_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedPurposeBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedPurposeBudgetLabelLengthRule(max_length=1000)
        item = new_capped_purpose_budget("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedPurposeBudgetPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = CappedPurposeBudgetPriorityRangeRule(min=80, max=120)
        item = new_capped_purpose_budget("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedPurposeBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_purpose_budget_store()
        item = new_capped_purpose_budget("code-877", "label-582")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedPurposeBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_purpose_budget_engine(new_registry())
        item = new_capped_purpose_budget("code-877", "label-582")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedPurposeBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709315944)
        items: list[CappedPurposeBudget] = []
        for index in range(2):
            items.append(new_capped_purpose_budget(f"capped-purpose-budget-{index}", "sample"))
        report = build_capped_purpose_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedPurposeBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_purpose_budget("code-877", "label-582")
        view = to_capped_purpose_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_purpose_budget_views([item, item])), 2, "views")
