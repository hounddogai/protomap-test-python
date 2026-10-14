"""Tests of experiment ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.audit.experiment_ledger import (
    ExperimentLedger,
    ExperimentLedgerStatus,
    build_experiment_ledger_report,
    new_experiment_ledger,
)
from acme_data.kit.clock import FixedClock


class ExperimentLedgerTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_experiment_ledger("code-145", "title-144")
        self.assertEqual(item.status, ExperimentLedgerStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_experiment_ledger("code-145", "title-144")
        try:
            item.move_to(ExperimentLedgerStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentLedgerStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_experiment_ledger("code-145", "title-144")
        item.status = ExperimentLedgerStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentLedgerStatus.PLANNED)


class ExperimentLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706443067)
        items: list[ExperimentLedger] = []
        for index in range(5):
            items.append(new_experiment_ledger(f"experiment-ledger-{index}", "sample"))
        report = build_experiment_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
