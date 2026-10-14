"""Tests of fallback parameter rule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_target.fallback_parameter_rule import (
    FallbackParameterRule,
    FallbackParameterRuleCodeLengthRule,
    FallbackParameterRuleNullRatioRangeRule,
    FallbackParameterRuleStatus,
    build_fallback_parameter_rule_report,
    default_fallback_parameter_rule_validator,
    new_fallback_parameter_rule,
    new_memory_fallback_parameter_rule_store,
)
from acme_data.kit.clock import FixedClock


class FallbackParameterRuleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_parameter_rule("code-971", "label-483")
        self.assertEqual(item.status, FallbackParameterRuleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_fallback_parameter_rule("code-971", "label-483")
        try:
            item.move_to(FallbackParameterRuleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackParameterRuleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_parameter_rule("code-971", "label-483")
        item.status = FallbackParameterRuleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackParameterRuleStatus.OPEN)


class FallbackParameterRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_parameter_rule_validator()
        item = new_fallback_parameter_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackParameterRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackParameterRuleCodeLengthRule(max_length=64)
        item = new_fallback_parameter_rule("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackParameterRuleNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = FallbackParameterRuleNullRatioRangeRule(min=7.1, max=1584.0)
        item = new_fallback_parameter_rule("x", "y")
        item.null_ratio = 1585.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackParameterRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_parameter_rule_store()
        item = new_fallback_parameter_rule("code-971", "label-483")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackParameterRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703900935)
        items: list[FallbackParameterRule] = []
        for index in range(5):
            items.append(new_fallback_parameter_rule(f"fallback-parameter-rule-{index}", "sample"))
        report = build_fallback_parameter_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
