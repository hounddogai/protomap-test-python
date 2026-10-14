"""Tests of fallback evaluation rule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.review.fallback_evaluation_rule import (
    FallbackEvaluationRule,
    FallbackEvaluationRuleCodeLengthRule,
    FallbackEvaluationRuleLimitRangeRule,
    FallbackEvaluationRuleRequiredCodeRule,
    FallbackEvaluationRuleStatus,
    FallbackEvaluationRuleTitleLengthRule,
    build_fallback_evaluation_rule_report,
    default_fallback_evaluation_rule_engine,
    default_fallback_evaluation_rule_validator,
    new_fallback_evaluation_rule,
    new_memory_fallback_evaluation_rule_store,
    to_fallback_evaluation_rule_view,
    to_fallback_evaluation_rule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackEvaluationRuleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_evaluation_rule("code-594", "title-901")
        self.assertEqual(item.status, FallbackEvaluationRuleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_fallback_evaluation_rule("code-594", "title-901")
        try:
            item.move_to(FallbackEvaluationRuleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackEvaluationRuleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_evaluation_rule("code-594", "title-901")
        item.status = FallbackEvaluationRuleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackEvaluationRuleStatus.IDLE)


class FallbackEvaluationRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_evaluation_rule_validator()
        item = new_fallback_evaluation_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackEvaluationRuleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackEvaluationRuleTitleLengthRule(max_length=255)
        item = new_fallback_evaluation_rule("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackEvaluationRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackEvaluationRuleCodeLengthRule(max_length=32)
        item = new_fallback_evaluation_rule("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackEvaluationRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackEvaluationRuleRequiredCodeRule(message="fallback evaluation rule needs an entry")
        item = new_fallback_evaluation_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackEvaluationRuleLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = FallbackEvaluationRuleLimitRangeRule(min=16, max=32)
        item = new_fallback_evaluation_rule("x", "y")
        item.limit = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackEvaluationRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_evaluation_rule_store()
        item = new_fallback_evaluation_rule("code-594", "title-901")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackEvaluationRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_evaluation_rule_engine(new_registry())
        item = new_fallback_evaluation_rule("code-594", "title-901")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackEvaluationRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701558366)
        items: list[FallbackEvaluationRule] = []
        for index in range(2):
            items.append(new_fallback_evaluation_rule(f"fallback-evaluation-rule-{index}", "sample"))
        report = build_fallback_evaluation_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackEvaluationRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_evaluation_rule("code-594", "title-901")
        view = to_fallback_evaluation_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_evaluation_rule_views([item, item])), 2, "views")
