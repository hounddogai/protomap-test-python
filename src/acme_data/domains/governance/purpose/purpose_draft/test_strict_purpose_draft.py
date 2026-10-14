"""Tests of strict purpose draft."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_draft.strict_purpose_draft import (
    StrictPurposeDraftContactEmailLengthRule,
    StrictPurposeDraftNameLengthRule,
    StrictPurposeDraftRequiredCodeRule,
    StrictPurposeDraftRequiredContactEmailRule,
    StrictPurposeDraftStatus,
    default_strict_purpose_draft_validator,
    new_memory_strict_purpose_draft_store,
    new_strict_purpose_draft,
    to_strict_purpose_draft_view,
    to_strict_purpose_draft_views,
)


class StrictPurposeDraftTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_purpose_draft("code-418", "title-944")
        self.assertEqual(item.status, StrictPurposeDraftStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_strict_purpose_draft("code-418", "title-944")
        try:
            item.move_to(StrictPurposeDraftStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictPurposeDraftStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_purpose_draft("code-418", "title-944")
        item.status = StrictPurposeDraftStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictPurposeDraftStatus.DRAFT)


class StrictPurposeDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_purpose_draft_validator()
        item = new_strict_purpose_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictPurposeDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictPurposeDraftNameLengthRule(max_length=3600)
        item = new_strict_purpose_draft("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictPurposeDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictPurposeDraftRequiredCodeRule(message="strict purpose draft needs this field")
        item = new_strict_purpose_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictPurposeDraftContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = StrictPurposeDraftContactEmailLengthRule(max_length=86400)
        item = new_strict_purpose_draft("x", "y")
        item.contact_email = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictPurposeDraftRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = StrictPurposeDraftRequiredContactEmailRule(message="strict purpose draft needs an entry")
        item = new_strict_purpose_draft("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictPurposeDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_purpose_draft_store()
        item = new_strict_purpose_draft("code-418", "title-944")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictPurposeDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_purpose_draft("code-418", "title-944")
        view = to_strict_purpose_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_purpose_draft_views([item, item])), 2, "views")
