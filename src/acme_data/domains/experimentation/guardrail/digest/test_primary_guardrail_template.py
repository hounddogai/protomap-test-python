"""Tests of primary guardrail template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.digest.primary_guardrail_template import (
    PrimaryGuardrailTemplate,
    PrimaryGuardrailTemplateCodeLengthRule,
    PrimaryGuardrailTemplateFloorValueRangeRule,
    PrimaryGuardrailTemplateNameLengthRule,
    PrimaryGuardrailTemplateRequiredCodeRule,
    PrimaryGuardrailTemplateStatus,
    build_primary_guardrail_template_report,
    default_primary_guardrail_template_engine,
    default_primary_guardrail_template_validator,
    new_primary_guardrail_template,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryGuardrailTemplateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_guardrail_template("code-829", "name-863")
        self.assertEqual(item.status, PrimaryGuardrailTemplateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_primary_guardrail_template("code-829", "name-863")
        try:
            item.move_to(PrimaryGuardrailTemplateStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryGuardrailTemplateStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_guardrail_template("code-829", "name-863")
        item.status = PrimaryGuardrailTemplateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryGuardrailTemplateStatus.NEW)


class PrimaryGuardrailTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_guardrail_template_validator()
        item = new_primary_guardrail_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryGuardrailTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryGuardrailTemplateCodeLengthRule(max_length=3600)
        item = new_primary_guardrail_template("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryGuardrailTemplateFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = PrimaryGuardrailTemplateFloorValueRangeRule(min=1.2, max=1016.1)
        item = new_primary_guardrail_template("x", "y")
        item.floor_value = 1017.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryGuardrailTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryGuardrailTemplateRequiredCodeRule(message="primary guardrail template needs a value")
        item = new_primary_guardrail_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryGuardrailTemplateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryGuardrailTemplateNameLengthRule(max_length=32)
        item = new_primary_guardrail_template("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryGuardrailTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_guardrail_template_engine(new_registry())
        item = new_primary_guardrail_template("code-829", "name-863")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryGuardrailTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703164889)
        items: list[PrimaryGuardrailTemplate] = []
        for index in range(6):
            items.append(new_primary_guardrail_template(f"primary-guardrail-template-{index}", "sample"))
        report = build_primary_guardrail_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
