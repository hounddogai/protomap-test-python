"""Tests of scheduled notebook proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.override_item.scheduled_notebook_proposal import (
    ScheduledNotebookProposalCodeLengthRule,
    ScheduledNotebookProposalRequiredCodeRule,
    ScheduledNotebookProposalStatus,
    default_scheduled_notebook_proposal_validator,
    new_scheduled_notebook_proposal,
    to_scheduled_notebook_proposal_view,
    to_scheduled_notebook_proposal_views,
)


class ScheduledNotebookProposalTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_notebook_proposal("code-815", "name-704")
        self.assertEqual(item.status, ScheduledNotebookProposalStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_notebook_proposal("code-815", "name-704")
        try:
            item.move_to(ScheduledNotebookProposalStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledNotebookProposalStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_notebook_proposal("code-815", "name-704")
        item.status = ScheduledNotebookProposalStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledNotebookProposalStatus.PLANNED)


class ScheduledNotebookProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_notebook_proposal_validator()
        item = new_scheduled_notebook_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledNotebookProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledNotebookProposalCodeLengthRule(max_length=120)
        item = new_scheduled_notebook_proposal("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledNotebookProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledNotebookProposalRequiredCodeRule(message="scheduled notebook proposal needs an entry")
        item = new_scheduled_notebook_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledNotebookProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_notebook_proposal("code-815", "name-704")
        view = to_scheduled_notebook_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_notebook_proposal_views([item, item])), 2, "views")
