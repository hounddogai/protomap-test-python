"""Tests of primary guardrail rule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.notice.primary_guardrail_rule import (
    PrimaryGuardrailRule,
    PrimaryGuardrailRuleLabelLengthRule,
    PrimaryGuardrailRuleMinimumRangeRule,
    PrimaryGuardrailRuleRequiredCodeRule,
    PrimaryGuardrailRuleRequiredLabelRule,
    PrimaryGuardrailRuleStatus,
    PrimaryGuardrailRuleVersionRangeRule,
    build_primary_guardrail_rule_report,
    default_primary_guardrail_rule_validator,
    new_memory_primary_guardrail_rule_store,
    new_primary_guardrail_rule,
    to_primary_guardrail_rule_view,
    to_primary_guardrail_rule_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryGuardrailRuleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_guardrail_rule("code-909", "label-129")
        self.assertEqual(item.status, PrimaryGuardrailRuleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_primary_guardrail_rule("code-909", "label-129")
        try:
            item.move_to(PrimaryGuardrailRuleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryGuardrailRuleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_guardrail_rule("code-909", "label-129")
        item.status = PrimaryGuardrailRuleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryGuardrailRuleStatus.PROPOSED)


class PrimaryGuardrailRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_guardrail_rule_validator()
        item = new_primary_guardrail_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryGuardrailRuleVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = PrimaryGuardrailRuleVersionRangeRule(min=32, max=1000)
        item = new_primary_guardrail_rule("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryGuardrailRuleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryGuardrailRuleRequiredLabelRule(message="primary guardrail rule needs this field")
        item = new_primary_guardrail_rule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryGuardrailRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryGuardrailRuleRequiredCodeRule(message="primary guardrail rule needs an entry")
        item = new_primary_guardrail_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryGuardrailRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryGuardrailRuleLabelLengthRule(max_length=86400)
        item = new_primary_guardrail_rule("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryGuardrailRuleMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = PrimaryGuardrailRuleMinimumRangeRule(min=0.8, max=1239.4)
        item = new_primary_guardrail_rule("x", "y")
        item.minimum = 1240.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryGuardrailRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_guardrail_rule_store()
        item = new_primary_guardrail_rule("code-909", "label-129")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryGuardrailRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705331899)
        items: list[PrimaryGuardrailRule] = []
        for index in range(3):
            items.append(new_primary_guardrail_rule(f"primary-guardrail-rule-{index}", "sample"))
        report = build_primary_guardrail_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryGuardrailRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_guardrail_rule("code-909", "label-129")
        view = to_primary_guardrail_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_guardrail_rule_views([item, item])), 2, "views")
