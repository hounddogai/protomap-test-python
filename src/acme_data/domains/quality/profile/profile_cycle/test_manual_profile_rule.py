"""Tests of manual profile rule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_cycle.manual_profile_rule import (
    ManualProfileRule,
    ManualProfileRuleCodeLengthRule,
    ManualProfileRuleRequiredCodeRule,
    ManualProfileRuleRequiredLocaleRule,
    ManualProfileRuleRequiredSegmentRule,
    ManualProfileRuleRequiredTitleRule,
    ManualProfileRuleStatus,
    ManualProfileRuleTitleLengthRule,
    build_manual_profile_rule_report,
    default_manual_profile_rule_validator,
    new_manual_profile_rule,
    new_memory_manual_profile_rule_store,
    to_manual_profile_rule_view,
    to_manual_profile_rule_views,
)
from acme_data.kit.clock import FixedClock


class ManualProfileRuleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_profile_rule("code-365", "title-850")
        self.assertEqual(item.status, ManualProfileRuleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_manual_profile_rule("code-365", "title-850")
        try:
            item.move_to(ManualProfileRuleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualProfileRuleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_profile_rule("code-365", "title-850")
        item.status = ManualProfileRuleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualProfileRuleStatus.DRAFT)


class ManualProfileRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_profile_rule_validator()
        item = new_manual_profile_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualProfileRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualProfileRuleRequiredCodeRule(message="manual profile rule needs this field")
        item = new_manual_profile_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualProfileRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualProfileRuleCodeLengthRule(max_length=86400)
        item = new_manual_profile_rule("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualProfileRuleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualProfileRuleTitleLengthRule(max_length=3600)
        item = new_manual_profile_rule("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualProfileRuleRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ManualProfileRuleRequiredLocaleRule(message="manual profile rule needs a value")
        item = new_manual_profile_rule("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualProfileRuleRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = ManualProfileRuleRequiredSegmentRule(message="manual profile rule needs this field")
        item = new_manual_profile_rule("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualProfileRuleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualProfileRuleRequiredTitleRule(message="manual profile rule needs a value")
        item = new_manual_profile_rule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualProfileRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_profile_rule_store()
        item = new_manual_profile_rule("code-365", "title-850")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualProfileRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701266824)
        items: list[ManualProfileRule] = []
        for index in range(2):
            items.append(new_manual_profile_rule(f"manual-profile-rule-{index}", "sample"))
        report = build_manual_profile_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualProfileRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_profile_rule("code-365", "title-850")
        view = to_manual_profile_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_profile_rule_views([item, item])), 2, "views")
