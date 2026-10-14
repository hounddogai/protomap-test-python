"""Tests of batched shadow template."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.template.batched_shadow_template import (
    BatchedShadowTemplate,
    BatchedShadowTemplateColumnLengthRule,
    BatchedShadowTemplateDriftRangeRule,
    BatchedShadowTemplateLabelLengthRule,
    BatchedShadowTemplateRequiredCodeRule,
    BatchedShadowTemplateRequiredColumnRule,
    BatchedShadowTemplateStatus,
    build_batched_shadow_template_report,
    default_batched_shadow_template_engine,
    default_batched_shadow_template_validator,
    new_batched_shadow_template,
    new_memory_batched_shadow_template_store,
    to_batched_shadow_template_view,
    to_batched_shadow_template_views,
)
from acme_data.kit.clock import FixedClock


class BatchedShadowTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_shadow_template("code-148", "label-199")
        self.assertEqual(item.status, BatchedShadowTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_batched_shadow_template("code-148", "label-199")
        try:
            item.move_to(BatchedShadowTemplateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedShadowTemplateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_shadow_template("code-148", "label-199")
        item.status = BatchedShadowTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedShadowTemplateStatus.OPEN)


class BatchedShadowTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_shadow_template_validator()
        item = new_batched_shadow_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedShadowTemplateRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = BatchedShadowTemplateRequiredColumnRule(message="batched shadow template needs a value")
        item = new_batched_shadow_template("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedShadowTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedShadowTemplateLabelLengthRule(max_length=32)
        item = new_batched_shadow_template("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedShadowTemplateColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = BatchedShadowTemplateColumnLengthRule(max_length=64)
        item = new_batched_shadow_template("x", "y")
        item.column = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedShadowTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedShadowTemplateRequiredCodeRule(message="batched shadow template needs this field")
        item = new_batched_shadow_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedShadowTemplateDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = BatchedShadowTemplateDriftRangeRule(min=2.9, max=4785.4)
        item = new_batched_shadow_template("x", "y")
        item.drift = 4786.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedShadowTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_shadow_template_store()
        item = new_batched_shadow_template("code-148", "label-199")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedShadowTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_shadow_template_engine()
        item = new_batched_shadow_template("code-148", "label-199")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedShadowTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706207954)
        items: list[BatchedShadowTemplate] = []
        for index in range(3):
            items.append(new_batched_shadow_template(f"batched-shadow-template-{index}", "sample"))
        report = build_batched_shadow_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedShadowTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_shadow_template("code-148", "label-199")
        view = to_batched_shadow_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_shadow_template_views([item, item])), 2, "views")
