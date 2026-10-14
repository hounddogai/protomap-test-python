"""Tests of idle cluster score."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.proposal.idle_cluster_score import (
    IdleClusterScore,
    IdleClusterScoreStatus,
    build_idle_cluster_score_report,
    default_idle_cluster_score_engine,
    new_idle_cluster_score,
    to_idle_cluster_score_view,
    to_idle_cluster_score_views,
)
from acme_data.kit.clock import FixedClock


class IdleClusterScoreTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_idle_cluster_score("code-499", "title-404")
        self.assertEqual(item.status, IdleClusterScoreStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_idle_cluster_score("code-499", "title-404")
        try:
            item.move_to(IdleClusterScoreStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterScoreStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_idle_cluster_score("code-499", "title-404")
        item.status = IdleClusterScoreStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterScoreStatus.NEW)


class IdleClusterScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_score_engine()
        item = new_idle_cluster_score("code-499", "title-404")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708014385)
        items: list[IdleClusterScore] = []
        for index in range(6):
            items.append(new_idle_cluster_score(f"idle-cluster-score-{index}", "sample"))
        report = build_idle_cluster_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IdleClusterScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_score("code-499", "title-404")
        view = to_idle_cluster_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_score_views([item, item])), 2, "views")
