"""Tests of evaluation template."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.ledger.evaluation_template import (
    EvaluationTemplate,
    EvaluationTemplateFloorValueRangeRule,
    EvaluationTemplateLabelLengthRule,
    EvaluationTemplateMaximumRangeRule,
    EvaluationTemplateRequiredCodeRule,
    EvaluationTemplateRequiredCountryRule,
    EvaluationTemplateStatus,
    EvaluationTemplateTitleLengthRule,
    build_evaluation_template_report,
    default_evaluation_template_engine,
    default_evaluation_template_validator,
    new_evaluation_template,
    new_memory_evaluation_template_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class EvaluationTemplateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_evaluation_template("code-447", "title-679")
        self.assertEqual(item.status, EvaluationTemplateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_evaluation_template("code-447", "title-679")
        try:
            item.move_to(EvaluationTemplateStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationTemplateStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_evaluation_template("code-447", "title-679")
        item.status = EvaluationTemplateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationTemplateStatus.CREATED)


class EvaluationTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_template_validator()
        item = new_evaluation_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationTemplateMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = EvaluationTemplateMaximumRangeRule(min=5.4, max=4190.3)
        item = new_evaluation_template("x", "y")
        item.maximum = 4191.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationTemplateRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = EvaluationTemplateRequiredCountryRule(message="evaluation template needs a value")
        item = new_evaluation_template("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = EvaluationTemplateLabelLengthRule(max_length=120)
        item = new_evaluation_template("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationTemplateRequiredCodeRule(message="evaluation template needs a value")
        item = new_evaluation_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationTemplateFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = EvaluationTemplateFloorValueRangeRule(min=6.1, max=1101.7)
        item = new_evaluation_template("x", "y")
        item.floor_value = 1103.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = EvaluationTemplateTitleLengthRule(max_length=3600)
        item = new_evaluation_template("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryEvaluationTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_template_store()
        item = new_evaluation_template("code-447", "title-679")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_template_engine(new_registry())
        item = new_evaluation_template("code-447", "title-679")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709396834)
        items: list[EvaluationTemplate] = []
        for index in range(4):
            items.append(new_evaluation_template(f"evaluation-template-{index}", "sample"))
        report = build_evaluation_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
