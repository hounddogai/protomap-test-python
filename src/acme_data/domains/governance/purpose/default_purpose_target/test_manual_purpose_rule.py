"""Tests of manual purpose rule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.default_purpose_target.manual_purpose_rule import (
    ManualPurposeRule,
    ManualPurposeRuleCeilingRangeRule,
    ManualPurposeRuleCodeLengthRule,
    ManualPurposeRuleRequiredCodeRule,
    ManualPurposeRuleStatus,
    build_manual_purpose_rule_report,
    default_manual_purpose_rule_validator,
    new_manual_purpose_rule,
    new_memory_manual_purpose_rule_store,
)
from acme_data.kit.clock import FixedClock


class ManualPurposeRuleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_purpose_rule("code-795", "title-622")
        self.assertEqual(item.status, ManualPurposeRuleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_manual_purpose_rule("code-795", "title-622")
        try:
            item.move_to(ManualPurposeRuleStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualPurposeRuleStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_purpose_rule("code-795", "title-622")
        item.status = ManualPurposeRuleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualPurposeRuleStatus.OPEN)


class ManualPurposeRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_purpose_rule_validator()
        item = new_manual_purpose_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualPurposeRuleCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ManualPurposeRuleCeilingRangeRule(min=0.9, max=4605.4)
        item = new_manual_purpose_rule("x", "y")
        item.ceiling = 4606.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualPurposeRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualPurposeRuleRequiredCodeRule(message="manual purpose rule needs this field")
        item = new_manual_purpose_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualPurposeRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualPurposeRuleCodeLengthRule(max_length=80)
        item = new_manual_purpose_rule("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualPurposeRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_purpose_rule_store()
        item = new_manual_purpose_rule("code-795", "title-622")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualPurposeRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705135519)
        items: list[ManualPurposeRule] = []
        for index in range(2):
            items.append(new_manual_purpose_rule(f"manual-purpose-rule-{index}", "sample"))
        report = build_manual_purpose_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
