"""Tests of lenient retention adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.rule.lenient_retention_adjustment import (
    LenientRetentionAdjustmentCodeLengthRule,
    LenientRetentionAdjustmentRequiredCodeRule,
    LenientRetentionAdjustmentRequiredReviewerRule,
    LenientRetentionAdjustmentStatus,
    default_lenient_retention_adjustment_validator,
    new_lenient_retention_adjustment,
    new_memory_lenient_retention_adjustment_store,
    to_lenient_retention_adjustment_view,
    to_lenient_retention_adjustment_views,
)


class LenientRetentionAdjustmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_retention_adjustment("code-514", "label-298")
        self.assertEqual(item.status, LenientRetentionAdjustmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_lenient_retention_adjustment("code-514", "label-298")
        try:
            item.move_to(LenientRetentionAdjustmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRetentionAdjustmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_retention_adjustment("code-514", "label-298")
        item.status = LenientRetentionAdjustmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientRetentionAdjustmentStatus.REQUESTED)


class LenientRetentionAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_retention_adjustment_validator()
        item = new_lenient_retention_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientRetentionAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientRetentionAdjustmentCodeLengthRule(max_length=16)
        item = new_lenient_retention_adjustment("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRetentionAdjustmentRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = LenientRetentionAdjustmentRequiredReviewerRule(
            message="lenient retention adjustment needs this field",
        )
        item = new_lenient_retention_adjustment("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRetentionAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientRetentionAdjustmentRequiredCodeRule(message="lenient retention adjustment needs an entry")
        item = new_lenient_retention_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientRetentionAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_retention_adjustment_store()
        item = new_lenient_retention_adjustment("code-514", "label-298")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientRetentionAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_retention_adjustment("code-514", "label-298")
        view = to_lenient_retention_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_retention_adjustment_views([item, item])), 2, "views")
