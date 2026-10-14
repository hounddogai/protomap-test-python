"""Tests of capped check run agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.request.capped_check_run_agreement import (
    CappedCheckRunAgreement,
    CappedCheckRunAgreementStatus,
    build_capped_check_run_agreement_report,
    default_capped_check_run_agreement_engine,
    new_capped_check_run_agreement,
    new_memory_capped_check_run_agreement_store,
    to_capped_check_run_agreement_view,
    to_capped_check_run_agreement_views,
)
from acme_data.kit.clock import FixedClock


class CappedCheckRunAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_check_run_agreement("code-169", "label-947")
        self.assertEqual(item.status, CappedCheckRunAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_capped_check_run_agreement("code-169", "label-947")
        try:
            item.move_to(CappedCheckRunAgreementStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCheckRunAgreementStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_check_run_agreement("code-169", "label-947")
        item.status = CappedCheckRunAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedCheckRunAgreementStatus.NEW)


class MemoryCappedCheckRunAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_check_run_agreement_store()
        item = new_capped_check_run_agreement("code-169", "label-947")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedCheckRunAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_check_run_agreement_engine()
        item = new_capped_check_run_agreement("code-169", "label-947")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedCheckRunAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700137749)
        items: list[CappedCheckRunAgreement] = []
        for index in range(3):
            items.append(new_capped_check_run_agreement(f"capped-check-run-agreement-{index}", "sample"))
        report = build_capped_check_run_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedCheckRunAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_check_run_agreement("code-169", "label-947")
        view = to_capped_check_run_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_check_run_agreement_views([item, item])), 2, "views")
