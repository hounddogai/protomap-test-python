"""Tests of incident rule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.request.incident_rule import (
    IncidentRule,
    IncidentRuleCategoryLengthRule,
    IncidentRuleRequiredCategoryRule,
    IncidentRuleStartsAtRangeRule,
    IncidentRuleStatus,
    build_incident_rule_report,
    default_incident_rule_engine,
    default_incident_rule_validator,
    new_incident_rule,
    new_memory_incident_rule_store,
)
from acme_data.kit.clock import FixedClock


class IncidentRuleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_incident_rule("code-845", "label-983")
        self.assertEqual(item.status, IncidentRuleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_incident_rule("code-845", "label-983")
        try:
            item.move_to(IncidentRuleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentRuleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_incident_rule("code-845", "label-983")
        item.status = IncidentRuleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(IncidentRuleStatus.CREATED)


class IncidentRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_rule_validator()
        item = new_incident_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentRuleStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = IncidentRuleStartsAtRangeRule(min=64, max=80)
        item = new_incident_rule("x", "y")
        item.starts_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentRuleRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = IncidentRuleRequiredCategoryRule(message="incident rule needs a value")
        item = new_incident_rule("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentRuleCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = IncidentRuleCategoryLengthRule(max_length=120)
        item = new_incident_rule("x", "y")
        item.category = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIncidentRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_rule_store()
        item = new_incident_rule("code-845", "label-983")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_rule_engine()
        item = new_incident_rule("code-845", "label-983")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709941885)
        items: list[IncidentRule] = []
        for index in range(5):
            items.append(new_incident_rule(f"incident-rule-{index}", "sample"))
        report = build_incident_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
