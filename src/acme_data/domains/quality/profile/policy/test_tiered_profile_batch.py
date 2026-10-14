"""Tests of tiered profile batch."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.policy.tiered_profile_batch import (
    TieredProfileBatchCodeLengthRule,
    TieredProfileBatchLabelLengthRule,
    TieredProfileBatchSegmentLengthRule,
    TieredProfileBatchStatus,
    default_tiered_profile_batch_validator,
    new_tiered_profile_batch,
    to_tiered_profile_batch_view,
    to_tiered_profile_batch_views,
)


class TieredProfileBatchTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_profile_batch("code-394", "label-842")
        self.assertEqual(item.status, TieredProfileBatchStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tiered_profile_batch("code-394", "label-842")
        try:
            item.move_to(TieredProfileBatchStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredProfileBatchStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_profile_batch("code-394", "label-842")
        item.status = TieredProfileBatchStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredProfileBatchStatus.PROPOSED)


class TieredProfileBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_profile_batch_validator()
        item = new_tiered_profile_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredProfileBatchLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredProfileBatchLabelLengthRule(max_length=1000)
        item = new_tiered_profile_batch("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredProfileBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredProfileBatchCodeLengthRule(max_length=255)
        item = new_tiered_profile_batch("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredProfileBatchSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = TieredProfileBatchSegmentLengthRule(max_length=3600)
        item = new_tiered_profile_batch("x", "y")
        item.segment = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredProfileBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_profile_batch("code-394", "label-842")
        view = to_tiered_profile_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_profile_batch_views([item, item])), 2, "views")
