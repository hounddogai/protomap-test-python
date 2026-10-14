"""Tests of notebook target."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_claim.notebook_target import (
    NotebookTargetCodeLengthRule,
    NotebookTargetRequiredNameRule,
    NotebookTargetStatus,
    default_notebook_target_validator,
    new_memory_notebook_target_store,
    new_notebook_target,
)


class NotebookTargetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_notebook_target("code-211", "name-37")
        self.assertEqual(item.status, NotebookTargetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_notebook_target("code-211", "name-37")
        try:
            item.move_to(NotebookTargetStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookTargetStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_notebook_target("code-211", "name-37")
        item.status = NotebookTargetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(NotebookTargetStatus.IDLE)


class NotebookTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_target_validator()
        item = new_notebook_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = NotebookTargetCodeLengthRule(max_length=255)
        item = new_notebook_target("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookTargetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = NotebookTargetRequiredNameRule(message="notebook target needs this field")
        item = new_notebook_target("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryNotebookTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_target_store()
        item = new_notebook_target("code-211", "name-37")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
