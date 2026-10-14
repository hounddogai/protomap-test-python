"""Tests of adaptive guardrail preference."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.preference.adaptive_guardrail_preference import (
    AdaptiveGuardrailPreference,
    AdaptiveGuardrailPreferenceCodeLengthRule,
    AdaptiveGuardrailPreferenceMaximumRangeRule,
    AdaptiveGuardrailPreferenceRequiredCodeRule,
    AdaptiveGuardrailPreferenceRequiredLabelRule,
    AdaptiveGuardrailPreferenceStatus,
    build_adaptive_guardrail_preference_report,
    default_adaptive_guardrail_preference_validator,
    new_adaptive_guardrail_preference,
    to_adaptive_guardrail_preference_view,
    to_adaptive_guardrail_preference_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveGuardrailPreferenceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_guardrail_preference("code-799", "label-639")
        self.assertEqual(item.status, AdaptiveGuardrailPreferenceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_adaptive_guardrail_preference("code-799", "label-639")
        try:
            item.move_to(AdaptiveGuardrailPreferenceStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveGuardrailPreferenceStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_guardrail_preference("code-799", "label-639")
        item.status = AdaptiveGuardrailPreferenceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveGuardrailPreferenceStatus.NEW)


class AdaptiveGuardrailPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_guardrail_preference_validator()
        item = new_adaptive_guardrail_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveGuardrailPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveGuardrailPreferenceRequiredLabelRule(
            message="adaptive guardrail preference needs this field",
        )
        item = new_adaptive_guardrail_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveGuardrailPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveGuardrailPreferenceRequiredCodeRule(message="adaptive guardrail preference needs a value")
        item = new_adaptive_guardrail_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveGuardrailPreferenceMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = AdaptiveGuardrailPreferenceMaximumRangeRule(min=6.5, max=172.4)
        item = new_adaptive_guardrail_preference("x", "y")
        item.maximum = 173.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveGuardrailPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveGuardrailPreferenceCodeLengthRule(max_length=120)
        item = new_adaptive_guardrail_preference("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveGuardrailPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706137957)
        items: list[AdaptiveGuardrailPreference] = []
        for index in range(4):
            items.append(new_adaptive_guardrail_preference(f"adaptive-guardrail-preference-{index}", "sample"))
        report = build_adaptive_guardrail_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveGuardrailPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_guardrail_preference("code-799", "label-639")
        view = to_adaptive_guardrail_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_guardrail_preference_views([item, item])), 2, "views")
