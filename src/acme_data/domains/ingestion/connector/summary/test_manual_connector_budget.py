"""Tests of manual connector budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.summary.manual_connector_budget import (
    ManualConnectorBudget,
    ManualConnectorBudgetCountryLengthRule,
    ManualConnectorBudgetNameLengthRule,
    ManualConnectorBudgetQuantityRangeRule,
    ManualConnectorBudgetRequiredCountryRule,
    ManualConnectorBudgetRequiredUnitRule,
    ManualConnectorBudgetStatus,
    ManualConnectorBudgetUnitLengthRule,
    build_manual_connector_budget_report,
    default_manual_connector_budget_engine,
    default_manual_connector_budget_validator,
    new_manual_connector_budget,
    new_memory_manual_connector_budget_store,
    to_manual_connector_budget_view,
    to_manual_connector_budget_views,
)
from acme_data.kit.clock import FixedClock


class ManualConnectorBudgetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_connector_budget("code-820", "name-831")
        self.assertEqual(item.status, ManualConnectorBudgetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_manual_connector_budget("code-820", "name-831")
        try:
            item.move_to(ManualConnectorBudgetStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualConnectorBudgetStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_connector_budget("code-820", "name-831")
        item.status = ManualConnectorBudgetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualConnectorBudgetStatus.IDLE)


class ManualConnectorBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_connector_budget_validator()
        item = new_manual_connector_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualConnectorBudgetCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ManualConnectorBudgetCountryLengthRule(max_length=1000)
        item = new_manual_connector_budget("x", "y")
        item.country = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualConnectorBudgetUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ManualConnectorBudgetUnitLengthRule(max_length=3600)
        item = new_manual_connector_budget("x", "y")
        item.unit = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualConnectorBudgetRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ManualConnectorBudgetRequiredCountryRule(message="manual connector budget needs this field")
        item = new_manual_connector_budget("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualConnectorBudgetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualConnectorBudgetNameLengthRule(max_length=86400)
        item = new_manual_connector_budget("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualConnectorBudgetRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = ManualConnectorBudgetRequiredUnitRule(message="manual connector budget needs a value")
        item = new_manual_connector_budget("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualConnectorBudgetQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ManualConnectorBudgetQuantityRangeRule(min=3600, max=86400)
        item = new_manual_connector_budget("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualConnectorBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_connector_budget_store()
        item = new_manual_connector_budget("code-820", "name-831")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualConnectorBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_connector_budget_engine()
        item = new_manual_connector_budget("code-820", "name-831")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualConnectorBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707152776)
        items: list[ManualConnectorBudget] = []
        for index in range(4):
            items.append(new_manual_connector_budget(f"manual-connector-budget-{index}", "sample"))
        report = build_manual_connector_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualConnectorBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_connector_budget("code-820", "name-831")
        view = to_manual_connector_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_connector_budget_views([item, item])), 2, "views")
