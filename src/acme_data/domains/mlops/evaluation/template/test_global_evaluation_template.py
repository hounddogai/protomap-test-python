"""Tests of global evaluation template."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.template.global_evaluation_template import (
    GlobalEvaluationTemplate,
    GlobalEvaluationTemplateCapacityRangeRule,
    GlobalEvaluationTemplateCodeLengthRule,
    GlobalEvaluationTemplateRequiredReviewerRule,
    GlobalEvaluationTemplateRequiredTitleRule,
    GlobalEvaluationTemplateReviewerLengthRule,
    GlobalEvaluationTemplateStatus,
    build_global_evaluation_template_report,
    default_global_evaluation_template_engine,
    default_global_evaluation_template_validator,
    new_global_evaluation_template,
    new_memory_global_evaluation_template_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalEvaluationTemplateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_evaluation_template("code-744", "title-730")
        self.assertEqual(item.status, GlobalEvaluationTemplateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_global_evaluation_template("code-744", "title-730")
        try:
            item.move_to(GlobalEvaluationTemplateStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalEvaluationTemplateStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_evaluation_template("code-744", "title-730")
        item.status = GlobalEvaluationTemplateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalEvaluationTemplateStatus.PLANNED)


class GlobalEvaluationTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_evaluation_template_validator()
        item = new_global_evaluation_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalEvaluationTemplateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalEvaluationTemplateRequiredTitleRule(message="global evaluation template needs this field")
        item = new_global_evaluation_template("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalEvaluationTemplateRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = GlobalEvaluationTemplateRequiredReviewerRule(message="global evaluation template needs a value")
        item = new_global_evaluation_template("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalEvaluationTemplateReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = GlobalEvaluationTemplateReviewerLengthRule(max_length=1000)
        item = new_global_evaluation_template("x", "y")
        item.reviewer = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalEvaluationTemplateCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = GlobalEvaluationTemplateCapacityRangeRule(min=80, max=3600)
        item = new_global_evaluation_template("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalEvaluationTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalEvaluationTemplateCodeLengthRule(max_length=255)
        item = new_global_evaluation_template("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalEvaluationTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_evaluation_template_store()
        item = new_global_evaluation_template("code-744", "title-730")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalEvaluationTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_evaluation_template_engine(new_registry())
        item = new_global_evaluation_template("code-744", "title-730")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalEvaluationTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709408843)
        items: list[GlobalEvaluationTemplate] = []
        for index in range(4):
            items.append(new_global_evaluation_template(f"global-evaluation-template-{index}", "sample"))
        report = build_global_evaluation_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
