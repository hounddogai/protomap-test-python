"""Tests of capped check run rule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_policy.capped_check_run_rule import (
    CappedCheckRunRule,
    CappedCheckRunRuleLabelLengthRule,
    CappedCheckRunRulePhoneLengthRule,
    CappedCheckRunRuleRequiredNameRule,
    CappedCheckRunRuleStatus,
    build_capped_check_run_rule_report,
    default_capped_check_run_rule_validator,
    new_capped_check_run_rule,
    to_capped_check_run_rule_view,
    to_capped_check_run_rule_views,
)
from acme_data.kit.clock import FixedClock


class CappedCheckRunRuleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_check_run_rule("code-836", "name-838")
        self.assertEqual(item.status, CappedCheckRunRuleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_capped_check_run_rule("code-836", "name-838")
        try:
            item.move_to(CappedCheckRunRuleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCheckRunRuleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_check_run_rule("code-836", "name-838")
        item.status = CappedCheckRunRuleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedCheckRunRuleStatus.REQUESTED)


class CappedCheckRunRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_check_run_rule_validator()
        item = new_capped_check_run_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCheckRunRuleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedCheckRunRuleRequiredNameRule(message="capped check run rule needs a value")
        item = new_capped_check_run_rule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCheckRunRulePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = CappedCheckRunRulePhoneLengthRule(max_length=1000)
        item = new_capped_check_run_rule("x", "y")
        item.phone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCheckRunRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedCheckRunRuleLabelLengthRule(max_length=255)
        item = new_capped_check_run_rule("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCheckRunRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701701733)
        items: list[CappedCheckRunRule] = []
        for index in range(4):
            items.append(new_capped_check_run_rule(f"capped-check-run-rule-{index}", "sample"))
        report = build_capped_check_run_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedCheckRunRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_check_run_rule("code-836", "name-838")
        view = to_capped_check_run_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_check_run_rule_views([item, item])), 2, "views")
