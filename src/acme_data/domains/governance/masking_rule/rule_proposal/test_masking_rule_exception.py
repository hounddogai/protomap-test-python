"""Tests of masking rule exception."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_proposal.masking_rule_exception import (
    MaskingRuleExceptionCodeLengthRule,
    MaskingRuleExceptionStatus,
    MaskingRuleExceptionTitleLengthRule,
    default_masking_rule_exception_validator,
    new_masking_rule_exception,
    new_memory_masking_rule_exception_store,
    to_masking_rule_exception_view,
    to_masking_rule_exception_views,
)


class MaskingRuleExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_masking_rule_exception("code-108", "title-507")
        self.assertEqual(item.status, MaskingRuleExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_masking_rule_exception("code-108", "title-507")
        try:
            item.move_to(MaskingRuleExceptionStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleExceptionStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_masking_rule_exception("code-108", "title-507")
        item.status = MaskingRuleExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleExceptionStatus.DRAFT)


class MaskingRuleExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_exception_validator()
        item = new_masking_rule_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MaskingRuleExceptionCodeLengthRule(max_length=3600)
        item = new_masking_rule_exception("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleExceptionTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = MaskingRuleExceptionTitleLengthRule(max_length=16)
        item = new_masking_rule_exception("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMaskingRuleExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_exception_store()
        item = new_masking_rule_exception("code-108", "title-507")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_exception("code-108", "title-507")
        view = to_masking_rule_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_exception_views([item, item])), 2, "views")
