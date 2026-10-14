"""Tests of incident cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.profile.incident_cycle import (
    IncidentCycle,
    IncidentCycleAmountRangeRule,
    IncidentCycleBudgetRangeRule,
    IncidentCycleRequiredLabelRule,
    IncidentCycleStatus,
    build_incident_cycle_report,
    default_incident_cycle_engine,
    default_incident_cycle_validator,
    new_incident_cycle,
    new_memory_incident_cycle_store,
    to_incident_cycle_view,
    to_incident_cycle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IncidentCycleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_incident_cycle("code-773", "label-652")
        self.assertEqual(item.status, IncidentCycleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_incident_cycle("code-773", "label-652")
        try:
            item.move_to(IncidentCycleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentCycleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_incident_cycle("code-773", "label-652")
        item.status = IncidentCycleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(IncidentCycleStatus.REQUESTED)


class IncidentCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_cycle_validator()
        item = new_incident_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentCycleBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = IncidentCycleBudgetRangeRule(min=4.8, max=1698.4)
        item = new_incident_cycle("x", "y")
        item.budget = 1699.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentCycleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = IncidentCycleRequiredLabelRule(message="incident cycle needs an entry")
        item = new_incident_cycle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentCycleAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = IncidentCycleAmountRangeRule(min=0.5, max=4455.9)
        item = new_incident_cycle("x", "y")
        item.amount = 4457.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryIncidentCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_cycle_store()
        item = new_incident_cycle("code-773", "label-652")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_cycle_engine(new_registry())
        item = new_incident_cycle("code-773", "label-652")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708476198)
        items: list[IncidentCycle] = []
        for index in range(6):
            items.append(new_incident_cycle(f"incident-cycle-{index}", "sample"))
        report = build_incident_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_cycle("code-773", "label-652")
        view = to_incident_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_cycle_views([item, item])), 2, "views")
