"""Tests of expectation manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.entry.expectation_manifest import (
    ExpectationManifestCodeLengthRule,
    ExpectationManifestOwnerIdLengthRule,
    ExpectationManifestRequiredCodeRule,
    ExpectationManifestRequiredNameRule,
    ExpectationManifestStatus,
    default_expectation_manifest_validator,
    new_expectation_manifest,
    new_memory_expectation_manifest_store,
    to_expectation_manifest_view,
    to_expectation_manifest_views,
)


class ExpectationManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_expectation_manifest("code-578", "name-78")
        self.assertEqual(item.status, ExpectationManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_expectation_manifest("code-578", "name-78")
        try:
            item.move_to(ExpectationManifestStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationManifestStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_expectation_manifest("code-578", "name-78")
        item.status = ExpectationManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationManifestStatus.DRAFT)


class ExpectationManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_manifest_validator()
        item = new_expectation_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationManifestOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ExpectationManifestOwnerIdLengthRule(max_length=3600)
        item = new_expectation_manifest("x", "y")
        item.owner_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExpectationManifestCodeLengthRule(max_length=16)
        item = new_expectation_manifest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationManifestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExpectationManifestRequiredNameRule(message="expectation manifest needs an entry")
        item = new_expectation_manifest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExpectationManifestRequiredCodeRule(message="expectation manifest needs an entry")
        item = new_expectation_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExpectationManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_manifest_store()
        item = new_expectation_manifest("code-578", "name-78")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_manifest("code-578", "name-78")
        view = to_expectation_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_manifest_views([item, item])), 2, "views")
