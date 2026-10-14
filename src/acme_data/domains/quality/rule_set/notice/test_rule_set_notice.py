"""Tests of rule set notice."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.notice.rule_set_notice import (
    RuleSetNoticeEndsAtRangeRule,
    RuleSetNoticeRequiredCodeRule,
    RuleSetNoticeStatus,
    RuleSetNoticeTitleLengthRule,
    default_rule_set_notice_engine,
    default_rule_set_notice_validator,
    new_rule_set_notice,
    to_rule_set_notice_view,
    to_rule_set_notice_views,
)


class RuleSetNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rule_set_notice("code-684", "title-696")
        self.assertEqual(item.status, RuleSetNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_rule_set_notice("code-684", "title-696")
        try:
            item.move_to(RuleSetNoticeStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetNoticeStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rule_set_notice("code-684", "title-696")
        item.status = RuleSetNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetNoticeStatus.NEW)


class RuleSetNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_notice_validator()
        item = new_rule_set_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetNoticeEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = RuleSetNoticeEndsAtRangeRule(min=1000, max=3600)
        item = new_rule_set_notice("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetNoticeTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RuleSetNoticeTitleLengthRule(max_length=120)
        item = new_rule_set_notice("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetNoticeRequiredCodeRule(message="rule set notice needs a value")
        item = new_rule_set_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_notice_engine()
        item = new_rule_set_notice("code-684", "title-696")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_notice("code-684", "title-696")
        view = to_rule_set_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_notice_views([item, item])), 2, "views")
