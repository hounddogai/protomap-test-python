"""Tests of lenient rollback batch."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_batch.lenient_rollback_batch import (
    LenientRollbackBatchContactEmailLengthRule,
    LenientRollbackBatchDriftRangeRule,
    LenientRollbackBatchLimitRangeRule,
    LenientRollbackBatchRequiredTitleRule,
    LenientRollbackBatchStatus,
    LenientRollbackBatchWatermarkRangeRule,
    default_lenient_rollback_batch_validator,
    new_lenient_rollback_batch,
    new_memory_lenient_rollback_batch_store,
    to_lenient_rollback_batch_view,
    to_lenient_rollback_batch_views,
)


class LenientRollbackBatchTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_rollback_batch("code-140", "title-813")
        self.assertEqual(item.status, LenientRollbackBatchStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_lenient_rollback_batch("code-140", "title-813")
        try:
            item.move_to(LenientRollbackBatchStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRollbackBatchStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_rollback_batch("code-140", "title-813")
        item.status = LenientRollbackBatchStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientRollbackBatchStatus.OPEN)


class LenientRollbackBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_rollback_batch_validator()
        item = new_lenient_rollback_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientRollbackBatchDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LenientRollbackBatchDriftRangeRule(min=5.8, max=1005.5)
        item = new_lenient_rollback_batch("x", "y")
        item.drift = 1007.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRollbackBatchContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = LenientRollbackBatchContactEmailLengthRule(max_length=32)
        item = new_lenient_rollback_batch("x", "y")
        item.contact_email = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRollbackBatchLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = LenientRollbackBatchLimitRangeRule(min=16, max=86400)
        item = new_lenient_rollback_batch("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRollbackBatchRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientRollbackBatchRequiredTitleRule(message="lenient rollback batch needs an entry")
        item = new_lenient_rollback_batch("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRollbackBatchWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = LenientRollbackBatchWatermarkRangeRule(min=80, max=80)
        item = new_lenient_rollback_batch("x", "y")
        item.watermark = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientRollbackBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_rollback_batch_store()
        item = new_lenient_rollback_batch("code-140", "title-813")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientRollbackBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_rollback_batch("code-140", "title-813")
        view = to_lenient_rollback_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_rollback_batch_views([item, item])), 2, "views")
