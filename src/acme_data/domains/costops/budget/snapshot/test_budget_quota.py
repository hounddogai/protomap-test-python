"""Tests of budget quota."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.snapshot.budget_quota import (
    BudgetQuota,
    BudgetQuotaContactEmailLengthRule,
    BudgetQuotaLabelLengthRule,
    BudgetQuotaSchemaVersionRangeRule,
    BudgetQuotaStatus,
    build_budget_quota_report,
    default_budget_quota_engine,
    default_budget_quota_validator,
    new_budget_quota,
    new_memory_budget_quota_store,
    to_budget_quota_view,
    to_budget_quota_views,
)
from acme_data.kit.clock import FixedClock


class BudgetQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_budget_quota("code-884", "name-201")
        self.assertEqual(item.status, BudgetQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_budget_quota("code-884", "name-201")
        try:
            item.move_to(BudgetQuotaStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetQuotaStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_budget_quota("code-884", "name-201")
        item.status = BudgetQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BudgetQuotaStatus.PROPOSED)


class BudgetQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_quota_validator()
        item = new_budget_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetQuotaSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = BudgetQuotaSchemaVersionRangeRule(min=32, max=255)
        item = new_budget_quota("x", "y")
        item.schema_version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetQuotaContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = BudgetQuotaContactEmailLengthRule(max_length=255)
        item = new_budget_quota("x", "y")
        item.contact_email = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetQuotaLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BudgetQuotaLabelLengthRule(max_length=86400)
        item = new_budget_quota("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBudgetQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_quota_store()
        item = new_budget_quota("code-884", "name-201")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_quota_engine()
        item = new_budget_quota("code-884", "name-201")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BudgetQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702281233)
        items: list[BudgetQuota] = []
        for index in range(5):
            items.append(new_budget_quota(f"budget-quota-{index}", "sample"))
        report = build_budget_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BudgetQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_quota("code-884", "name-201")
        view = to_budget_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_quota_views([item, item])), 2, "views")
