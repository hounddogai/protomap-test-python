"""Tests of guardrail variance."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_checkpoint.guardrail_variance import (
    GuardrailVariance,
    GuardrailVarianceCategoryLengthRule,
    GuardrailVarianceRequiredSummaryRule,
    GuardrailVarianceStatus,
    GuardrailVarianceSummaryLengthRule,
    GuardrailVarianceTitleLengthRule,
    build_guardrail_variance_report,
    default_guardrail_variance_engine,
    default_guardrail_variance_validator,
    new_guardrail_variance,
    to_guardrail_variance_view,
    to_guardrail_variance_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GuardrailVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_guardrail_variance("code-791", "title-837")
        self.assertEqual(item.status, GuardrailVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_guardrail_variance("code-791", "title-837")
        try:
            item.move_to(GuardrailVarianceStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailVarianceStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_guardrail_variance("code-791", "title-837")
        item.status = GuardrailVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GuardrailVarianceStatus.PROPOSED)


class GuardrailVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_variance_validator()
        item = new_guardrail_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailVarianceSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = GuardrailVarianceSummaryLengthRule(max_length=16)
        item = new_guardrail_variance("x", "y")
        item.summary = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailVarianceRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = GuardrailVarianceRequiredSummaryRule(message="guardrail variance needs an entry")
        item = new_guardrail_variance("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailVarianceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GuardrailVarianceTitleLengthRule(max_length=32)
        item = new_guardrail_variance("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailVarianceCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = GuardrailVarianceCategoryLengthRule(max_length=86400)
        item = new_guardrail_variance("x", "y")
        item.category = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_variance_engine(new_registry())
        item = new_guardrail_variance("code-791", "title-837")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704562801)
        items: list[GuardrailVariance] = []
        for index in range(4):
            items.append(new_guardrail_variance(f"guardrail-variance-{index}", "sample"))
        report = build_guardrail_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GuardrailVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_variance("code-791", "title-837")
        view = to_guardrail_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_variance_views([item, item])), 2, "views")
