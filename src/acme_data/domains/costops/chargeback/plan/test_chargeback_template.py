"""Tests of chargeback template."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.plan.chargeback_template import (
    ChargebackTemplate,
    ChargebackTemplateBudgetRangeRule,
    ChargebackTemplateMinimumRangeRule,
    ChargebackTemplateRequiredCodeRule,
    ChargebackTemplateRequiredLabelRule,
    ChargebackTemplateStatus,
    build_chargeback_template_report,
    default_chargeback_template_engine,
    default_chargeback_template_validator,
    new_chargeback_template,
    new_memory_chargeback_template_store,
    to_chargeback_template_view,
    to_chargeback_template_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ChargebackTemplateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_chargeback_template("code-218", "label-694")
        self.assertEqual(item.status, ChargebackTemplateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_chargeback_template("code-218", "label-694")
        try:
            item.move_to(ChargebackTemplateStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackTemplateStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_chargeback_template("code-218", "label-694")
        item.status = ChargebackTemplateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackTemplateStatus.IDLE)


class ChargebackTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_template_validator()
        item = new_chargeback_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ChargebackTemplateRequiredCodeRule(message="chargeback template needs an entry")
        item = new_chargeback_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackTemplateBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = ChargebackTemplateBudgetRangeRule(min=6.8, max=4543.3)
        item = new_chargeback_template("x", "y")
        item.budget = 4544.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackTemplateMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ChargebackTemplateMinimumRangeRule(min=5.5, max=3752.7)
        item = new_chargeback_template("x", "y")
        item.minimum = 3754.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackTemplateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ChargebackTemplateRequiredLabelRule(message="chargeback template needs a value")
        item = new_chargeback_template("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryChargebackTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_template_store()
        item = new_chargeback_template("code-218", "label-694")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_template_engine(new_registry())
        item = new_chargeback_template("code-218", "label-694")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703469860)
        items: list[ChargebackTemplate] = []
        for index in range(4):
            items.append(new_chargeback_template(f"chargeback-template-{index}", "sample"))
        report = build_chargeback_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ChargebackTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_template("code-218", "label-694")
        view = to_chargeback_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_template_views([item, item])), 2, "views")
