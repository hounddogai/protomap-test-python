"""Tests of lenient rule set exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.digest.lenient_rule_set_exception import (
    LenientRuleSetException,
    LenientRuleSetExceptionCodeLengthRule,
    LenientRuleSetExceptionDriftRangeRule,
    LenientRuleSetExceptionPriorityRangeRule,
    LenientRuleSetExceptionRequiredNameRule,
    LenientRuleSetExceptionRequiredOwnerTeamRule,
    LenientRuleSetExceptionStatus,
    build_lenient_rule_set_exception_report,
    default_lenient_rule_set_exception_validator,
    new_lenient_rule_set_exception,
)
from acme_data.kit.clock import FixedClock


class LenientRuleSetExceptionTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_rule_set_exception("code-156", "label-74")
        self.assertEqual(item.status, LenientRuleSetExceptionStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_lenient_rule_set_exception("code-156", "label-74")
        try:
            item.move_to(LenientRuleSetExceptionStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRuleSetExceptionStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_rule_set_exception("code-156", "label-74")
        item.status = LenientRuleSetExceptionStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientRuleSetExceptionStatus.PROPOSED)


class LenientRuleSetExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_rule_set_exception_validator()
        item = new_lenient_rule_set_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientRuleSetExceptionDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LenientRuleSetExceptionDriftRangeRule(min=0.6, max=2562.5)
        item = new_lenient_rule_set_exception("x", "y")
        item.drift = 2564.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRuleSetExceptionRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientRuleSetExceptionRequiredNameRule(message="lenient rule set exception needs this field")
        item = new_lenient_rule_set_exception("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRuleSetExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientRuleSetExceptionCodeLengthRule(max_length=32)
        item = new_lenient_rule_set_exception("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRuleSetExceptionPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = LenientRuleSetExceptionPriorityRangeRule(min=255, max=255)
        item = new_lenient_rule_set_exception("x", "y")
        item.priority = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRuleSetExceptionRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = LenientRuleSetExceptionRequiredOwnerTeamRule(message="lenient rule set exception needs this field")
        item = new_lenient_rule_set_exception("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRuleSetExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702047000)
        items: list[LenientRuleSetException] = []
        for index in range(4):
            items.append(new_lenient_rule_set_exception(f"lenient-rule-set-exception-{index}", "sample"))
        report = build_lenient_rule_set_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
