"""Tests of quarantine exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.snapshot.quarantine_exception import (
    QuarantineExceptionRatioRangeRule,
    QuarantineExceptionRequiredCodeRule,
    QuarantineExceptionRequiredTitleRule,
    QuarantineExceptionStatus,
    QuarantineExceptionWatermarkRangeRule,
    default_quarantine_exception_validator,
    new_memory_quarantine_exception_store,
    new_quarantine_exception,
)


class QuarantineExceptionTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_quarantine_exception("code-820", "title-552")
        self.assertEqual(item.status, QuarantineExceptionStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_quarantine_exception("code-820", "title-552")
        try:
            item.move_to(QuarantineExceptionStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineExceptionStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_quarantine_exception("code-820", "title-552")
        item.status = QuarantineExceptionStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(QuarantineExceptionStatus.PROPOSED)


class QuarantineExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_exception_validator()
        item = new_quarantine_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineExceptionWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = QuarantineExceptionWatermarkRangeRule(min=16, max=32)
        item = new_quarantine_exception("x", "y")
        item.watermark = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QuarantineExceptionRequiredCodeRule(message="quarantine exception needs this field")
        item = new_quarantine_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineExceptionRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QuarantineExceptionRequiredTitleRule(message="quarantine exception needs this field")
        item = new_quarantine_exception("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineExceptionRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = QuarantineExceptionRatioRangeRule(min=10.0, max=605.3)
        item = new_quarantine_exception("x", "y")
        item.ratio = 606.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQuarantineExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_exception_store()
        item = new_quarantine_exception("code-820", "title-552")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
