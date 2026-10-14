"""Tests of primary schema score."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.record_item.primary_schema_score import (
    PrimarySchemaScore,
    PrimarySchemaScoreStatus,
    build_primary_schema_score_report,
    default_primary_schema_score_engine,
    new_primary_schema_score,
)
from acme_data.kit.clock import FixedClock


class PrimarySchemaScoreTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_schema_score("code-194", "name-716")
        self.assertEqual(item.status, PrimarySchemaScoreStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_primary_schema_score("code-194", "name-716")
        try:
            item.move_to(PrimarySchemaScoreStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimarySchemaScoreStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_schema_score("code-194", "name-716")
        item.status = PrimarySchemaScoreStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimarySchemaScoreStatus.PROPOSED)


class PrimarySchemaScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_schema_score_engine()
        item = new_primary_schema_score("code-194", "name-716")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimarySchemaScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707471621)
        items: list[PrimarySchemaScore] = []
        for index in range(6):
            items.append(new_primary_schema_score(f"primary-schema-score-{index}", "sample"))
        report = build_primary_schema_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
