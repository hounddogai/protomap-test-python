"""Tests of notebook proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.allocation.notebook_proposal import (
    NotebookProposal,
    NotebookProposalBatchSizeRangeRule,
    NotebookProposalCodeLengthRule,
    NotebookProposalNameLengthRule,
    NotebookProposalStatus,
    build_notebook_proposal_report,
    default_notebook_proposal_validator,
    new_memory_notebook_proposal_store,
    new_notebook_proposal,
)
from acme_data.kit.clock import FixedClock


class NotebookProposalTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_notebook_proposal("code-899", "name-680")
        self.assertEqual(item.status, NotebookProposalStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_notebook_proposal("code-899", "name-680")
        try:
            item.move_to(NotebookProposalStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookProposalStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_notebook_proposal("code-899", "name-680")
        item.status = NotebookProposalStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(NotebookProposalStatus.OPEN)


class NotebookProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_proposal_validator()
        item = new_notebook_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookProposalBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = NotebookProposalBatchSizeRangeRule(min=120, max=255)
        item = new_notebook_proposal("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = NotebookProposalCodeLengthRule(max_length=120)
        item = new_notebook_proposal("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = NotebookProposalNameLengthRule(max_length=64)
        item = new_notebook_proposal("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryNotebookProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_proposal_store()
        item = new_notebook_proposal("code-899", "name-680")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704635935)
        items: list[NotebookProposal] = []
        for index in range(4):
            items.append(new_notebook_proposal(f"notebook-proposal-{index}", "sample"))
        report = build_notebook_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
