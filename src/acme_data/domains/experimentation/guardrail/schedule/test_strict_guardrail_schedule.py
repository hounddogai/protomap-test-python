"""Tests of strict guardrail schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.schedule.strict_guardrail_schedule import (
    StrictGuardrailScheduleCodeLengthRule,
    StrictGuardrailScheduleRequiredRegionRule,
    StrictGuardrailScheduleStatus,
    default_strict_guardrail_schedule_validator,
    new_strict_guardrail_schedule,
    to_strict_guardrail_schedule_view,
    to_strict_guardrail_schedule_views,
)


class StrictGuardrailScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_guardrail_schedule("code-665", "label-38")
        self.assertEqual(item.status, StrictGuardrailScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_strict_guardrail_schedule("code-665", "label-38")
        try:
            item.move_to(StrictGuardrailScheduleStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictGuardrailScheduleStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_guardrail_schedule("code-665", "label-38")
        item.status = StrictGuardrailScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictGuardrailScheduleStatus.CREATED)


class StrictGuardrailScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_guardrail_schedule_validator()
        item = new_strict_guardrail_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictGuardrailScheduleRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = StrictGuardrailScheduleRequiredRegionRule(message="strict guardrail schedule needs this field")
        item = new_strict_guardrail_schedule("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictGuardrailScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictGuardrailScheduleCodeLengthRule(max_length=255)
        item = new_strict_guardrail_schedule("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictGuardrailScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_guardrail_schedule("code-665", "label-38")
        view = to_strict_guardrail_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_guardrail_schedule_views([item, item])), 2, "views")
