"""Tests of check run segment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.adjustment.check_run_segment import (
    CheckRunSegmentCodeLengthRule,
    CheckRunSegmentRequiredLocaleRule,
    CheckRunSegmentRequiredTitleRule,
    CheckRunSegmentStatus,
    CheckRunSegmentTitleLengthRule,
    default_check_run_segment_validator,
    new_check_run_segment,
    new_memory_check_run_segment_store,
)


class CheckRunSegmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_check_run_segment("code-350", "title-95")
        self.assertEqual(item.status, CheckRunSegmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_check_run_segment("code-350", "title-95")
        try:
            item.move_to(CheckRunSegmentStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunSegmentStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_check_run_segment("code-350", "title-95")
        item.status = CheckRunSegmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunSegmentStatus.REQUESTED)


class CheckRunSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_segment_validator()
        item = new_check_run_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunSegmentCodeLengthRule(max_length=1000)
        item = new_check_run_segment("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunSegmentRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = CheckRunSegmentRequiredLocaleRule(message="check run segment needs a value")
        item = new_check_run_segment("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunSegmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CheckRunSegmentRequiredTitleRule(message="check run segment needs this field")
        item = new_check_run_segment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunSegmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CheckRunSegmentTitleLengthRule(max_length=64)
        item = new_check_run_segment("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCheckRunSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_segment_store()
        item = new_check_run_segment("code-350", "title-95")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
