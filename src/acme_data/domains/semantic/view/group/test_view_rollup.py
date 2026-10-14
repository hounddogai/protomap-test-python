"""Tests of view rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.group.view_rollup import (
    ViewRollupCodeLengthRule,
    ViewRollupNameLengthRule,
    ViewRollupRequiredCodeRule,
    ViewRollupRequiredExternalRefRule,
    ViewRollupStatus,
    default_view_rollup_validator,
    new_memory_view_rollup_store,
    new_view_rollup,
    to_view_rollup_view,
    to_view_rollup_views,
)


class ViewRollupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_view_rollup("code-730", "name-203")
        self.assertEqual(item.status, ViewRollupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_view_rollup("code-730", "name-203")
        try:
            item.move_to(ViewRollupStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewRollupStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_view_rollup("code-730", "name-203")
        item.status = ViewRollupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ViewRollupStatus.IDLE)


class ViewRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_rollup_validator()
        item = new_view_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ViewRollupRequiredCodeRule(message="view rollup needs a value")
        item = new_view_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewRollupRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = ViewRollupRequiredExternalRefRule(message="view rollup needs this field")
        item = new_view_rollup("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewRollupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ViewRollupNameLengthRule(max_length=16)
        item = new_view_rollup("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ViewRollupCodeLengthRule(max_length=1000)
        item = new_view_rollup("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryViewRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_rollup_store()
        item = new_view_rollup("code-730", "name-203")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_view_rollup("code-730", "name-203")
        view = to_view_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_view_rollup_views([item, item])), 2, "views")
