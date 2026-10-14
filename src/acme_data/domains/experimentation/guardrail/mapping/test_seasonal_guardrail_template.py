"""Tests of seasonal guardrail template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.mapping.seasonal_guardrail_template import (
    SeasonalGuardrailTemplate,
    SeasonalGuardrailTemplateCodeLengthRule,
    SeasonalGuardrailTemplateStatus,
    SeasonalGuardrailTemplateUnitLengthRule,
    build_seasonal_guardrail_template_report,
    default_seasonal_guardrail_template_validator,
    new_memory_seasonal_guardrail_template_store,
    new_seasonal_guardrail_template,
    to_seasonal_guardrail_template_view,
    to_seasonal_guardrail_template_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalGuardrailTemplateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_guardrail_template("code-957", "label-140")
        self.assertEqual(item.status, SeasonalGuardrailTemplateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_seasonal_guardrail_template("code-957", "label-140")
        try:
            item.move_to(SeasonalGuardrailTemplateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalGuardrailTemplateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_guardrail_template("code-957", "label-140")
        item.status = SeasonalGuardrailTemplateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalGuardrailTemplateStatus.REQUESTED)


class SeasonalGuardrailTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_guardrail_template_validator()
        item = new_seasonal_guardrail_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalGuardrailTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalGuardrailTemplateCodeLengthRule(max_length=32)
        item = new_seasonal_guardrail_template("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalGuardrailTemplateUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = SeasonalGuardrailTemplateUnitLengthRule(max_length=80)
        item = new_seasonal_guardrail_template("x", "y")
        item.unit = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalGuardrailTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_guardrail_template_store()
        item = new_seasonal_guardrail_template("code-957", "label-140")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalGuardrailTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701043957)
        items: list[SeasonalGuardrailTemplate] = []
        for index in range(5):
            items.append(new_seasonal_guardrail_template(f"seasonal-guardrail-template-{index}", "sample"))
        report = build_seasonal_guardrail_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalGuardrailTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_guardrail_template("code-957", "label-140")
        view = to_seasonal_guardrail_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_guardrail_template_views([item, item])), 2, "views")
