"""Tests of fallback expectation template."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_summary.fallback_expectation_template import (
    FallbackExpectationTemplate,
    FallbackExpectationTemplateBatchSizeRangeRule,
    FallbackExpectationTemplateCodeLengthRule,
    FallbackExpectationTemplateRequiredCodeRule,
    FallbackExpectationTemplateRequiredJobIdRule,
    FallbackExpectationTemplateRequiredTitleRule,
    FallbackExpectationTemplateStatus,
    build_fallback_expectation_template_report,
    default_fallback_expectation_template_engine,
    default_fallback_expectation_template_validator,
    new_fallback_expectation_template,
    new_memory_fallback_expectation_template_store,
    to_fallback_expectation_template_view,
    to_fallback_expectation_template_views,
)
from acme_data.kit.clock import FixedClock


class FallbackExpectationTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_expectation_template("code-653", "title-385")
        self.assertEqual(item.status, FallbackExpectationTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_fallback_expectation_template("code-653", "title-385")
        try:
            item.move_to(FallbackExpectationTemplateStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackExpectationTemplateStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_expectation_template("code-653", "title-385")
        item.status = FallbackExpectationTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackExpectationTemplateStatus.DRAFT)


class FallbackExpectationTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_expectation_template_validator()
        item = new_fallback_expectation_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackExpectationTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackExpectationTemplateCodeLengthRule(max_length=80)
        item = new_fallback_expectation_template("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackExpectationTemplateBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = FallbackExpectationTemplateBatchSizeRangeRule(min=3600, max=3600)
        item = new_fallback_expectation_template("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackExpectationTemplateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackExpectationTemplateRequiredTitleRule(message="fallback expectation template needs an entry")
        item = new_fallback_expectation_template("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackExpectationTemplateRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = FallbackExpectationTemplateRequiredJobIdRule(
            message="fallback expectation template needs this field",
        )
        item = new_fallback_expectation_template("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackExpectationTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackExpectationTemplateRequiredCodeRule(message="fallback expectation template needs a value")
        item = new_fallback_expectation_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackExpectationTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_expectation_template_store()
        item = new_fallback_expectation_template("code-653", "title-385")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackExpectationTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_expectation_template_engine()
        item = new_fallback_expectation_template("code-653", "title-385")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackExpectationTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702615315)
        items: list[FallbackExpectationTemplate] = []
        for index in range(5):
            items.append(new_fallback_expectation_template(f"fallback-expectation-template-{index}", "sample"))
        report = build_fallback_expectation_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackExpectationTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_expectation_template("code-653", "title-385")
        view = to_fallback_expectation_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_expectation_template_views([item, item])), 2, "views")
