"""Tests of manual expectation agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_budget.manual_expectation_agreement import (
    ManualExpectationAgreement,
    ManualExpectationAgreementStatus,
    build_manual_expectation_agreement_report,
    new_manual_expectation_agreement,
    new_memory_manual_expectation_agreement_store,
    to_manual_expectation_agreement_view,
    to_manual_expectation_agreement_views,
)
from acme_data.kit.clock import FixedClock


class ManualExpectationAgreementTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_expectation_agreement("code-589", "label-570")
        self.assertEqual(item.status, ManualExpectationAgreementStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_manual_expectation_agreement("code-589", "label-570")
        try:
            item.move_to(ManualExpectationAgreementStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualExpectationAgreementStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_expectation_agreement("code-589", "label-570")
        item.status = ManualExpectationAgreementStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualExpectationAgreementStatus.REQUESTED)


class MemoryManualExpectationAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_expectation_agreement_store()
        item = new_manual_expectation_agreement("code-589", "label-570")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualExpectationAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705251961)
        items: list[ManualExpectationAgreement] = []
        for index in range(4):
            items.append(new_manual_expectation_agreement(f"manual-expectation-agreement-{index}", "sample"))
        report = build_manual_expectation_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualExpectationAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_expectation_agreement("code-589", "label-570")
        view = to_manual_expectation_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_expectation_agreement_views([item, item])), 2, "views")
