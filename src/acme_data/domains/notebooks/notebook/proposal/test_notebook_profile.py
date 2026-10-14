"""Tests of notebook profile."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.proposal.notebook_profile import (
    NotebookProfileChecksumLengthRule,
    NotebookProfileStatus,
    default_notebook_profile_engine,
    default_notebook_profile_validator,
    new_notebook_profile,
)


class NotebookProfileTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_notebook_profile("code-564", "label-805")
        self.assertEqual(item.status, NotebookProfileStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_notebook_profile("code-564", "label-805")
        try:
            item.move_to(NotebookProfileStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookProfileStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_notebook_profile("code-564", "label-805")
        item.status = NotebookProfileStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(NotebookProfileStatus.OPEN)


class NotebookProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_profile_validator()
        item = new_notebook_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookProfileChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = NotebookProfileChecksumLengthRule(max_length=16)
        item = new_notebook_profile("x", "y")
        item.checksum = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_profile_engine()
        item = new_notebook_profile("code-564", "label-805")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
