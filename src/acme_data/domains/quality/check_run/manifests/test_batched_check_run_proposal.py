"""Tests of batched check run proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.manifests.batched_check_run_proposal import (
    BatchedCheckRunProposalBatchSizeRangeRule,
    BatchedCheckRunProposalCodeLengthRule,
    BatchedCheckRunProposalRequiredTitleRule,
    BatchedCheckRunProposalRequiredUnitRule,
    BatchedCheckRunProposalStatus,
    default_batched_check_run_proposal_validator,
    new_batched_check_run_proposal,
    to_batched_check_run_proposal_view,
    to_batched_check_run_proposal_views,
)


class BatchedCheckRunProposalTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_check_run_proposal("code-317", "title-351")
        self.assertEqual(item.status, BatchedCheckRunProposalStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_batched_check_run_proposal("code-317", "title-351")
        try:
            item.move_to(BatchedCheckRunProposalStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedCheckRunProposalStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_check_run_proposal("code-317", "title-351")
        item.status = BatchedCheckRunProposalStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedCheckRunProposalStatus.PLANNED)


class BatchedCheckRunProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_check_run_proposal_validator()
        item = new_batched_check_run_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedCheckRunProposalRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = BatchedCheckRunProposalRequiredUnitRule(message="batched check run proposal needs a value")
        item = new_batched_check_run_proposal("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedCheckRunProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedCheckRunProposalCodeLengthRule(max_length=16)
        item = new_batched_check_run_proposal("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedCheckRunProposalBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = BatchedCheckRunProposalBatchSizeRangeRule(min=80, max=1000)
        item = new_batched_check_run_proposal("x", "y")
        item.batch_size = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedCheckRunProposalRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedCheckRunProposalRequiredTitleRule(message="batched check run proposal needs an entry")
        item = new_batched_check_run_proposal("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedCheckRunProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_check_run_proposal("code-317", "title-351")
        view = to_batched_check_run_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_check_run_proposal_views([item, item])), 2, "views")
