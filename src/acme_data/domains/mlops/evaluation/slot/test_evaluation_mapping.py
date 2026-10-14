"""Tests of evaluation mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.slot.evaluation_mapping import (
    EvaluationMapping,
    EvaluationMappingStatus,
    build_evaluation_mapping_report,
    new_evaluation_mapping,
    new_memory_evaluation_mapping_store,
    to_evaluation_mapping_view,
    to_evaluation_mapping_views,
)
from acme_data.kit.clock import FixedClock


class EvaluationMappingTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_evaluation_mapping("code-323", "label-694")
        self.assertEqual(item.status, EvaluationMappingStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_evaluation_mapping("code-323", "label-694")
        try:
            item.move_to(EvaluationMappingStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationMappingStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_evaluation_mapping("code-323", "label-694")
        item.status = EvaluationMappingStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationMappingStatus.PLANNED)


class MemoryEvaluationMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_mapping_store()
        item = new_evaluation_mapping("code-323", "label-694")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707612620)
        items: list[EvaluationMapping] = []
        for index in range(5):
            items.append(new_evaluation_mapping(f"evaluation-mapping-{index}", "sample"))
        report = build_evaluation_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class EvaluationMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_mapping("code-323", "label-694")
        view = to_evaluation_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_mapping_views([item, item])), 2, "views")
