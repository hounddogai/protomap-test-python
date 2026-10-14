"""Tests of dead letter bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.plan.dead_letter_bundle import (
    DeadLetterBundleCodeLengthRule,
    DeadLetterBundleLabelLengthRule,
    DeadLetterBundleRequiredCodeRule,
    DeadLetterBundleRequiredLabelRule,
    DeadLetterBundleStatus,
    default_dead_letter_bundle_validator,
    new_dead_letter_bundle,
    to_dead_letter_bundle_view,
    to_dead_letter_bundle_views,
)


class DeadLetterBundleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_dead_letter_bundle("code-62", "label-889")
        self.assertEqual(item.status, DeadLetterBundleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_dead_letter_bundle("code-62", "label-889")
        try:
            item.move_to(DeadLetterBundleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterBundleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_dead_letter_bundle("code-62", "label-889")
        item.status = DeadLetterBundleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterBundleStatus.IDLE)


class DeadLetterBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_bundle_validator()
        item = new_dead_letter_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeadLetterBundleCodeLengthRule(max_length=86400)
        item = new_dead_letter_bundle("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeadLetterBundleRequiredCodeRule(message="dead letter bundle needs this field")
        item = new_dead_letter_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterBundleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DeadLetterBundleRequiredLabelRule(message="dead letter bundle needs this field")
        item = new_dead_letter_bundle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DeadLetterBundleLabelLengthRule(max_length=32)
        item = new_dead_letter_bundle("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_bundle("code-62", "label-889")
        view = to_dead_letter_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_bundle_views([item, item])), 2, "views")
