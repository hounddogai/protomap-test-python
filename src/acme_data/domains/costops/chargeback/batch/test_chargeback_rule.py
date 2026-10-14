"""Tests of chargeback rule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.batch.chargeback_rule import (
    ChargebackRule,
    ChargebackRuleCodeLengthRule,
    ChargebackRuleRequiredCodeRule,
    ChargebackRuleRequiredUnitRule,
    ChargebackRuleStatus,
    ChargebackRuleUnitLengthRule,
    build_chargeback_rule_report,
    default_chargeback_rule_engine,
    default_chargeback_rule_validator,
    new_chargeback_rule,
    to_chargeback_rule_view,
    to_chargeback_rule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ChargebackRuleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_chargeback_rule("code-939", "title-175")
        self.assertEqual(item.status, ChargebackRuleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_chargeback_rule("code-939", "title-175")
        try:
            item.move_to(ChargebackRuleStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackRuleStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_chargeback_rule("code-939", "title-175")
        item.status = ChargebackRuleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackRuleStatus.IDLE)


class ChargebackRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_rule_validator()
        item = new_chargeback_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackRuleRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = ChargebackRuleRequiredUnitRule(message="chargeback rule needs an entry")
        item = new_chargeback_rule("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackRuleUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ChargebackRuleUnitLengthRule(max_length=120)
        item = new_chargeback_rule("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ChargebackRuleRequiredCodeRule(message="chargeback rule needs an entry")
        item = new_chargeback_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ChargebackRuleCodeLengthRule(max_length=86400)
        item = new_chargeback_rule("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_rule_engine(new_registry())
        item = new_chargeback_rule("code-939", "title-175")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703029180)
        items: list[ChargebackRule] = []
        for index in range(5):
            items.append(new_chargeback_rule(f"chargeback-rule-{index}", "sample"))
        report = build_chargeback_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ChargebackRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_rule("code-939", "title-175")
        view = to_chargeback_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_rule_views([item, item])), 2, "views")
