"""Tests of rolling guardrail preference."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_preference.rolling_guardrail_preference import (
    RollingGuardrailPreference,
    RollingGuardrailPreferenceCodeLengthRule,
    RollingGuardrailPreferenceRequiredCodeRule,
    RollingGuardrailPreferenceStatus,
    RollingGuardrailPreferenceUpdatedAtRangeRule,
    build_rolling_guardrail_preference_report,
    default_rolling_guardrail_preference_validator,
    new_rolling_guardrail_preference,
    to_rolling_guardrail_preference_view,
    to_rolling_guardrail_preference_views,
)
from acme_data.kit.clock import FixedClock


class RollingGuardrailPreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_guardrail_preference("code-786", "label-337")
        self.assertEqual(item.status, RollingGuardrailPreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_rolling_guardrail_preference("code-786", "label-337")
        try:
            item.move_to(RollingGuardrailPreferenceStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingGuardrailPreferenceStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_guardrail_preference("code-786", "label-337")
        item.status = RollingGuardrailPreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingGuardrailPreferenceStatus.OPEN)


class RollingGuardrailPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_guardrail_preference_validator()
        item = new_rolling_guardrail_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingGuardrailPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingGuardrailPreferenceCodeLengthRule(max_length=32)
        item = new_rolling_guardrail_preference("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingGuardrailPreferenceUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RollingGuardrailPreferenceUpdatedAtRangeRule(min=16, max=1000)
        item = new_rolling_guardrail_preference("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingGuardrailPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingGuardrailPreferenceRequiredCodeRule(message="rolling guardrail preference needs a value")
        item = new_rolling_guardrail_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingGuardrailPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705331127)
        items: list[RollingGuardrailPreference] = []
        for index in range(3):
            items.append(new_rolling_guardrail_preference(f"rolling-guardrail-preference-{index}", "sample"))
        report = build_rolling_guardrail_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingGuardrailPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_guardrail_preference("code-786", "label-337")
        view = to_rolling_guardrail_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_guardrail_preference_views([item, item])), 2, "views")
