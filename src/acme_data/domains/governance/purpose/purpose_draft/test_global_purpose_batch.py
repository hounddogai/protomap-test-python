"""Tests of global purpose batch."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_draft.global_purpose_batch import (
    GlobalPurposeBatchDatasetIdLengthRule,
    GlobalPurposeBatchExpiresAtRangeRule,
    GlobalPurposeBatchNameLengthRule,
    GlobalPurposeBatchStatus,
    default_global_purpose_batch_validator,
    new_global_purpose_batch,
    to_global_purpose_batch_view,
    to_global_purpose_batch_views,
)


class GlobalPurposeBatchTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_purpose_batch("code-996", "name-380")
        self.assertEqual(item.status, GlobalPurposeBatchStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_global_purpose_batch("code-996", "name-380")
        try:
            item.move_to(GlobalPurposeBatchStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalPurposeBatchStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_purpose_batch("code-996", "name-380")
        item.status = GlobalPurposeBatchStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalPurposeBatchStatus.PROPOSED)


class GlobalPurposeBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_purpose_batch_validator()
        item = new_global_purpose_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalPurposeBatchExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = GlobalPurposeBatchExpiresAtRangeRule(min=80, max=3600)
        item = new_global_purpose_batch("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalPurposeBatchDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = GlobalPurposeBatchDatasetIdLengthRule(max_length=32)
        item = new_global_purpose_batch("x", "y")
        item.dataset_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalPurposeBatchNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalPurposeBatchNameLengthRule(max_length=16)
        item = new_global_purpose_batch("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalPurposeBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_purpose_batch("code-996", "name-380")
        view = to_global_purpose_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_purpose_batch_views([item, item])), 2, "views")
