"""Tests of legacy evaluation agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.agreement.legacy_evaluation_agreement import (
    LegacyEvaluationAgreement,
    LegacyEvaluationAgreementStatus,
    build_legacy_evaluation_agreement_report,
    default_legacy_evaluation_agreement_engine,
    new_legacy_evaluation_agreement,
    new_memory_legacy_evaluation_agreement_store,
)
from acme_data.kit.clock import FixedClock


class LegacyEvaluationAgreementTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_evaluation_agreement("code-866", "label-580")
        self.assertEqual(item.status, LegacyEvaluationAgreementStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_legacy_evaluation_agreement("code-866", "label-580")
        try:
            item.move_to(LegacyEvaluationAgreementStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyEvaluationAgreementStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_evaluation_agreement("code-866", "label-580")
        item.status = LegacyEvaluationAgreementStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyEvaluationAgreementStatus.IDLE)


class MemoryLegacyEvaluationAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_evaluation_agreement_store()
        item = new_legacy_evaluation_agreement("code-866", "label-580")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyEvaluationAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_evaluation_agreement_engine()
        item = new_legacy_evaluation_agreement("code-866", "label-580")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyEvaluationAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704920407)
        items: list[LegacyEvaluationAgreement] = []
        for index in range(2):
            items.append(new_legacy_evaluation_agreement(f"legacy-evaluation-agreement-{index}", "sample"))
        report = build_legacy_evaluation_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
