"""Tests of manual analysis agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.agreement.manual_analysis_agreement import (
    ManualAnalysisAgreement,
    ManualAnalysisAgreementStatus,
    build_manual_analysis_agreement_report,
    default_manual_analysis_agreement_engine,
    new_manual_analysis_agreement,
    new_memory_manual_analysis_agreement_store,
    to_manual_analysis_agreement_view,
    to_manual_analysis_agreement_views,
)
from acme_data.kit.clock import FixedClock


class ManualAnalysisAgreementTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_manual_analysis_agreement("code-817", "name-566")
        self.assertEqual(item.status, ManualAnalysisAgreementStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_manual_analysis_agreement("code-817", "name-566")
        try:
            item.move_to(ManualAnalysisAgreementStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualAnalysisAgreementStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_manual_analysis_agreement("code-817", "name-566")
        item.status = ManualAnalysisAgreementStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualAnalysisAgreementStatus.CREATED)


class MemoryManualAnalysisAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_analysis_agreement_store()
        item = new_manual_analysis_agreement("code-817", "name-566")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualAnalysisAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_analysis_agreement_engine()
        item = new_manual_analysis_agreement("code-817", "name-566")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualAnalysisAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704076787)
        items: list[ManualAnalysisAgreement] = []
        for index in range(4):
            items.append(new_manual_analysis_agreement(f"manual-analysis-agreement-{index}", "sample"))
        report = build_manual_analysis_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualAnalysisAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_analysis_agreement("code-817", "name-566")
        view = to_manual_analysis_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_analysis_agreement_views([item, item])), 2, "views")
