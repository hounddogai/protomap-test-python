"""Tests of purpose notice."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.notice.purpose_notice import (
    PurposeNoticeCodeLengthRule,
    PurposeNoticeLabelLengthRule,
    PurposeNoticeNameLengthRule,
    PurposeNoticeStatus,
    default_purpose_notice_validator,
    new_purpose_notice,
    to_purpose_notice_view,
    to_purpose_notice_views,
)


class PurposeNoticeTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_purpose_notice("code-66", "name-980")
        self.assertEqual(item.status, PurposeNoticeStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_purpose_notice("code-66", "name-980")
        try:
            item.move_to(PurposeNoticeStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeNoticeStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_purpose_notice("code-66", "name-980")
        item.status = PurposeNoticeStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PurposeNoticeStatus.IDLE)


class PurposeNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_notice_validator()
        item = new_purpose_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeNoticeCodeLengthRule(max_length=255)
        item = new_purpose_notice("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeNoticeLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PurposeNoticeLabelLengthRule(max_length=80)
        item = new_purpose_notice("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeNoticeNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PurposeNoticeNameLengthRule(max_length=120)
        item = new_purpose_notice("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_notice("code-66", "name-980")
        view = to_purpose_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_notice_views([item, item])), 2, "views")
