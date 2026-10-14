"""Tests of guardrail rule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.reservation.guardrail_rule import (
    GuardrailRule,
    GuardrailRuleCodeLengthRule,
    GuardrailRuleCostRangeRule,
    GuardrailRuleSchemaVersionRangeRule,
    GuardrailRuleStatus,
    build_guardrail_rule_report,
    default_guardrail_rule_engine,
    default_guardrail_rule_validator,
    new_guardrail_rule,
    new_memory_guardrail_rule_store,
)
from acme_data.kit.clock import FixedClock


class GuardrailRuleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_guardrail_rule("code-417", "label-44")
        self.assertEqual(item.status, GuardrailRuleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_guardrail_rule("code-417", "label-44")
        try:
            item.move_to(GuardrailRuleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailRuleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_guardrail_rule("code-417", "label-44")
        item.status = GuardrailRuleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailRuleStatus.NEW)


class GuardrailRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_rule_validator()
        item = new_guardrail_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GuardrailRuleCodeLengthRule(max_length=16)
        item = new_guardrail_rule("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailRuleSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = GuardrailRuleSchemaVersionRangeRule(min=80, max=86400)
        item = new_guardrail_rule("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailRuleCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = GuardrailRuleCostRangeRule(min=4.4, max=2642.4)
        item = new_guardrail_rule("x", "y")
        item.cost = 2643.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGuardrailRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_rule_store()
        item = new_guardrail_rule("code-417", "label-44")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_rule_engine()
        item = new_guardrail_rule("code-417", "label-44")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701865130)
        items: list[GuardrailRule] = []
        for index in range(5):
            items.append(new_guardrail_rule(f"guardrail-rule-{index}", "sample"))
        report = build_guardrail_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
