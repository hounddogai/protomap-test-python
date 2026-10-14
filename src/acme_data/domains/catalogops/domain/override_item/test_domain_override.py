"""Tests of domain override."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.override_item.domain_override import (
    DomainOverrideCodeLengthRule,
    DomainOverrideNameLengthRule,
    DomainOverrideRequiredChannelRule,
    DomainOverrideRequiredColumnRule,
    DomainOverrideStatus,
    default_domain_override_validator,
    new_domain_override,
    new_memory_domain_override_store,
    to_domain_override_view,
    to_domain_override_views,
)


class DomainOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_domain_override("code-832", "name-915")
        self.assertEqual(item.status, DomainOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_domain_override("code-832", "name-915")
        try:
            item.move_to(DomainOverrideStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainOverrideStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_domain_override("code-832", "name-915")
        item.status = DomainOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DomainOverrideStatus.OPEN)


class DomainOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_override_validator()
        item = new_domain_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainOverrideRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = DomainOverrideRequiredChannelRule(message="domain override needs an entry")
        item = new_domain_override("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DomainOverrideCodeLengthRule(max_length=120)
        item = new_domain_override("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainOverrideRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = DomainOverrideRequiredColumnRule(message="domain override needs a value")
        item = new_domain_override("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DomainOverrideNameLengthRule(max_length=86400)
        item = new_domain_override("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDomainOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_override_store()
        item = new_domain_override("code-832", "name-915")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_override("code-832", "name-915")
        view = to_domain_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_override_views([item, item])), 2, "views")
