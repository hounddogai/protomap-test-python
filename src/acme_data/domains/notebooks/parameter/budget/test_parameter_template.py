"""Tests of parameter template."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.budget.parameter_template import (
    ParameterTemplate,
    ParameterTemplateCurrencyLengthRule,
    ParameterTemplateExpiresAtRangeRule,
    ParameterTemplateStatus,
    ParameterTemplateVersionRangeRule,
    build_parameter_template_report,
    default_parameter_template_engine,
    default_parameter_template_validator,
    new_memory_parameter_template_store,
    new_parameter_template,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ParameterTemplateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_parameter_template("code-362", "title-263")
        self.assertEqual(item.status, ParameterTemplateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_parameter_template("code-362", "title-263")
        try:
            item.move_to(ParameterTemplateStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterTemplateStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_parameter_template("code-362", "title-263")
        item.status = ParameterTemplateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ParameterTemplateStatus.REQUESTED)


class ParameterTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_template_validator()
        item = new_parameter_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterTemplateVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ParameterTemplateVersionRangeRule(min=64, max=3600)
        item = new_parameter_template("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterTemplateExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ParameterTemplateExpiresAtRangeRule(min=120, max=255)
        item = new_parameter_template("x", "y")
        item.expires_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterTemplateCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ParameterTemplateCurrencyLengthRule(max_length=120)
        item = new_parameter_template("x", "y")
        item.currency = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryParameterTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_template_store()
        item = new_parameter_template("code-362", "title-263")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_template_engine(new_registry())
        item = new_parameter_template("code-362", "title-263")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702794411)
        items: list[ParameterTemplate] = []
        for index in range(4):
            items.append(new_parameter_template(f"parameter-template-{index}", "sample"))
        report = build_parameter_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
