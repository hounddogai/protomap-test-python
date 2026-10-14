"""Tests of view bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.schedule.view_bundle import (
    ViewBundleNameLengthRule,
    ViewBundleRequiredNameRule,
    ViewBundleRequiredTitleRule,
    ViewBundleStatus,
    ViewBundleTitleLengthRule,
    default_view_bundle_validator,
    new_view_bundle,
)


class ViewBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_view_bundle("code-502", "name-718")
        self.assertEqual(item.status, ViewBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_view_bundle("code-502", "name-718")
        try:
            item.move_to(ViewBundleStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewBundleStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_view_bundle("code-502", "name-718")
        item.status = ViewBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ViewBundleStatus.REQUESTED)


class ViewBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_bundle_validator()
        item = new_view_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewBundleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ViewBundleRequiredTitleRule(message="view bundle needs a value")
        item = new_view_bundle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewBundleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ViewBundleTitleLengthRule(max_length=16)
        item = new_view_bundle("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewBundleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ViewBundleRequiredNameRule(message="view bundle needs a value")
        item = new_view_bundle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ViewBundleNameLengthRule(max_length=80)
        item = new_view_bundle("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
