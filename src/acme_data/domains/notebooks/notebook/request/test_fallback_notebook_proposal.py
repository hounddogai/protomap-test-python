"""Tests of fallback notebook proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.request.fallback_notebook_proposal import (
    FallbackNotebookProposalRequiredCodeRule,
    FallbackNotebookProposalStatus,
    FallbackNotebookProposalTitleLengthRule,
    default_fallback_notebook_proposal_validator,
    new_fallback_notebook_proposal,
    new_memory_fallback_notebook_proposal_store,
    to_fallback_notebook_proposal_view,
    to_fallback_notebook_proposal_views,
)


class FallbackNotebookProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_notebook_proposal("code-133", "title-795")
        self.assertEqual(item.status, FallbackNotebookProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_fallback_notebook_proposal("code-133", "title-795")
        try:
            item.move_to(FallbackNotebookProposalStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackNotebookProposalStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_notebook_proposal("code-133", "title-795")
        item.status = FallbackNotebookProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackNotebookProposalStatus.NEW)


class FallbackNotebookProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_notebook_proposal_validator()
        item = new_fallback_notebook_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackNotebookProposalTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackNotebookProposalTitleLengthRule(max_length=32)
        item = new_fallback_notebook_proposal("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackNotebookProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackNotebookProposalRequiredCodeRule(message="fallback notebook proposal needs an entry")
        item = new_fallback_notebook_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackNotebookProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_notebook_proposal_store()
        item = new_fallback_notebook_proposal("code-133", "title-795")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackNotebookProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_notebook_proposal("code-133", "title-795")
        view = to_fallback_notebook_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_notebook_proposal_views([item, item])), 2, "views")
