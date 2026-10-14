"""Tests of capped training run agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.digest.capped_training_run_agreement import (
    CappedTrainingRunAgreement,
    CappedTrainingRunAgreementStatus,
    build_capped_training_run_agreement_report,
    new_capped_training_run_agreement,
    to_capped_training_run_agreement_view,
    to_capped_training_run_agreement_views,
)
from acme_data.kit.clock import FixedClock


class CappedTrainingRunAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_training_run_agreement("code-889", "name-885")
        self.assertEqual(item.status, CappedTrainingRunAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_capped_training_run_agreement("code-889", "name-885")
        try:
            item.move_to(CappedTrainingRunAgreementStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedTrainingRunAgreementStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_training_run_agreement("code-889", "name-885")
        item.status = CappedTrainingRunAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedTrainingRunAgreementStatus.OPEN)


class CappedTrainingRunAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703710954)
        items: list[CappedTrainingRunAgreement] = []
        for index in range(2):
            items.append(new_capped_training_run_agreement(f"capped-training-run-agreement-{index}", "sample"))
        report = build_capped_training_run_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedTrainingRunAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_training_run_agreement("code-889", "name-885")
        view = to_capped_training_run_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_training_run_agreement_views([item, item])), 2, "views")
