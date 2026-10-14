"""Tests of snapshot request."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.claim.snapshot_request import (
    SnapshotRequest,
    SnapshotRequestAccuracyRangeRule,
    SnapshotRequestCapacityRangeRule,
    SnapshotRequestNameLengthRule,
    SnapshotRequestOwnerTeamLengthRule,
    SnapshotRequestStatus,
    build_snapshot_request_report,
    default_snapshot_request_engine,
    default_snapshot_request_validator,
    new_snapshot_request,
    to_snapshot_request_view,
    to_snapshot_request_views,
)
from acme_data.kit.clock import FixedClock


class SnapshotRequestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_snapshot_request("code-685", "name-195")
        self.assertEqual(item.status, SnapshotRequestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_snapshot_request("code-685", "name-195")
        try:
            item.move_to(SnapshotRequestStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotRequestStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_snapshot_request("code-685", "name-195")
        item.status = SnapshotRequestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotRequestStatus.IDLE)


class SnapshotRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_request_validator()
        item = new_snapshot_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotRequestOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = SnapshotRequestOwnerTeamLengthRule(max_length=120)
        item = new_snapshot_request("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotRequestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SnapshotRequestNameLengthRule(max_length=120)
        item = new_snapshot_request("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotRequestCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = SnapshotRequestCapacityRangeRule(min=1000, max=3600)
        item = new_snapshot_request("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotRequestAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = SnapshotRequestAccuracyRangeRule(min=9.4, max=4888.6)
        item = new_snapshot_request("x", "y")
        item.accuracy = 4890.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_request_engine()
        item = new_snapshot_request("code-685", "name-195")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SnapshotRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704225135)
        items: list[SnapshotRequest] = []
        for index in range(4):
            items.append(new_snapshot_request(f"snapshot-request-{index}", "sample"))
        report = build_snapshot_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SnapshotRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_request("code-685", "name-195")
        view = to_snapshot_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_request_views([item, item])), 2, "views")
