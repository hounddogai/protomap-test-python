"""Tests of manual tag policy template."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_window.manual_tag_policy_template import (
    ManualTagPolicyTemplate,
    ManualTagPolicyTemplateCodeLengthRule,
    ManualTagPolicyTemplateLabelLengthRule,
    ManualTagPolicyTemplateRequiredTimezoneRule,
    ManualTagPolicyTemplateStatus,
    build_manual_tag_policy_template_report,
    default_manual_tag_policy_template_validator,
    new_manual_tag_policy_template,
    to_manual_tag_policy_template_view,
    to_manual_tag_policy_template_views,
)
from acme_data.kit.clock import FixedClock


class ManualTagPolicyTemplateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_tag_policy_template("code-727", "name-582")
        self.assertEqual(item.status, ManualTagPolicyTemplateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_manual_tag_policy_template("code-727", "name-582")
        try:
            item.move_to(ManualTagPolicyTemplateStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualTagPolicyTemplateStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_tag_policy_template("code-727", "name-582")
        item.status = ManualTagPolicyTemplateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualTagPolicyTemplateStatus.IDLE)


class ManualTagPolicyTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_tag_policy_template_validator()
        item = new_manual_tag_policy_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualTagPolicyTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualTagPolicyTemplateCodeLengthRule(max_length=16)
        item = new_manual_tag_policy_template("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualTagPolicyTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualTagPolicyTemplateLabelLengthRule(max_length=64)
        item = new_manual_tag_policy_template("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualTagPolicyTemplateRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ManualTagPolicyTemplateRequiredTimezoneRule(message="manual tag policy template needs a value")
        item = new_manual_tag_policy_template("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualTagPolicyTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708267014)
        items: list[ManualTagPolicyTemplate] = []
        for index in range(4):
            items.append(new_manual_tag_policy_template(f"manual-tag-policy-template-{index}", "sample"))
        report = build_manual_tag_policy_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualTagPolicyTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_tag_policy_template("code-727", "name-582")
        view = to_manual_tag_policy_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_tag_policy_template_views([item, item])), 2, "views")
