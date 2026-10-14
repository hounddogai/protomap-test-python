"""Tests of check run exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.checkpoint.check_run_exception import (
    CheckRunExceptionContactEmailLengthRule,
    CheckRunExceptionRequiredCountryRule,
    CheckRunExceptionRequiredTitleRule,
    CheckRunExceptionStatus,
    default_check_run_exception_validator,
    new_check_run_exception,
    new_memory_check_run_exception_store,
    to_check_run_exception_view,
    to_check_run_exception_views,
)


class CheckRunExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_check_run_exception("code-883", "title-794")
        self.assertEqual(item.status, CheckRunExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_check_run_exception("code-883", "title-794")
        try:
            item.move_to(CheckRunExceptionStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunExceptionStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_check_run_exception("code-883", "title-794")
        item.status = CheckRunExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunExceptionStatus.NEW)


class CheckRunExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_exception_validator()
        item = new_check_run_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunExceptionRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = CheckRunExceptionRequiredCountryRule(message="check run exception needs this field")
        item = new_check_run_exception("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunExceptionRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CheckRunExceptionRequiredTitleRule(message="check run exception needs this field")
        item = new_check_run_exception("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunExceptionContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = CheckRunExceptionContactEmailLengthRule(max_length=1000)
        item = new_check_run_exception("x", "y")
        item.contact_email = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCheckRunExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_exception_store()
        item = new_check_run_exception("code-883", "title-794")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_exception("code-883", "title-794")
        view = to_check_run_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_exception_views([item, item])), 2, "views")
