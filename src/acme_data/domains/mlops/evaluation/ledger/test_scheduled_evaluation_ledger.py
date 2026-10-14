"""Tests of scheduled evaluation ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.ledger.scheduled_evaluation_ledger import (
    ScheduledEvaluationLedgerStatus,
    new_scheduled_evaluation_ledger,
)


class ScheduledEvaluationLedgerTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_evaluation_ledger("code-213", "title-667")
        self.assertEqual(item.status, ScheduledEvaluationLedgerStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_scheduled_evaluation_ledger("code-213", "title-667")
        try:
            item.move_to(ScheduledEvaluationLedgerStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledEvaluationLedgerStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_evaluation_ledger("code-213", "title-667")
        item.status = ScheduledEvaluationLedgerStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledEvaluationLedgerStatus.CREATED)
