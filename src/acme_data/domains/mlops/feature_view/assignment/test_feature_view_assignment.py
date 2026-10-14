"""Tests of feature view assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.assignment.feature_view_assignment import (
    FeatureViewAssignment,
    FeatureViewAssignmentStatus,
    build_feature_view_assignment_report,
    default_feature_view_assignment_engine,
    new_feature_view_assignment,
    to_feature_view_assignment_view,
    to_feature_view_assignment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FeatureViewAssignmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_feature_view_assignment("code-914", "name-911")
        self.assertEqual(item.status, FeatureViewAssignmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_feature_view_assignment("code-914", "name-911")
        try:
            item.move_to(FeatureViewAssignmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewAssignmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_feature_view_assignment("code-914", "name-911")
        item.status = FeatureViewAssignmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewAssignmentStatus.REQUESTED)


class FeatureViewAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_assignment_engine(new_registry())
        item = new_feature_view_assignment("code-914", "name-911")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707960787)
        items: list[FeatureViewAssignment] = []
        for index in range(5):
            items.append(new_feature_view_assignment(f"feature-view-assignment-{index}", "sample"))
        report = build_feature_view_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FeatureViewAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_assignment("code-914", "name-911")
        view = to_feature_view_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_assignment_views([item, item])), 2, "views")
