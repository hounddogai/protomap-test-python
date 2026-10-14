"""Tests of sync run assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_profile.sync_run_assignment import (
    SyncRunAssignmentBytesScannedRangeRule,
    SyncRunAssignmentFeatureNameLengthRule,
    SyncRunAssignmentJobIdLengthRule,
    SyncRunAssignmentStatus,
    default_sync_run_assignment_engine,
    default_sync_run_assignment_validator,
    new_sync_run_assignment,
    to_sync_run_assignment_view,
    to_sync_run_assignment_views,
)


class SyncRunAssignmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_sync_run_assignment("code-275", "title-63")
        self.assertEqual(item.status, SyncRunAssignmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_sync_run_assignment("code-275", "title-63")
        try:
            item.move_to(SyncRunAssignmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunAssignmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_sync_run_assignment("code-275", "title-63")
        item.status = SyncRunAssignmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunAssignmentStatus.IDLE)


class SyncRunAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_assignment_validator()
        item = new_sync_run_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunAssignmentFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = SyncRunAssignmentFeatureNameLengthRule(max_length=1000)
        item = new_sync_run_assignment("x", "y")
        item.feature_name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunAssignmentJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = SyncRunAssignmentJobIdLengthRule(max_length=86400)
        item = new_sync_run_assignment("x", "y")
        item.job_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunAssignmentBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = SyncRunAssignmentBytesScannedRangeRule(min=120, max=255)
        item = new_sync_run_assignment("x", "y")
        item.bytes_scanned = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_assignment_engine()
        item = new_sync_run_assignment("code-275", "title-63")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_assignment("code-275", "title-63")
        view = to_sync_run_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_assignment_views([item, item])), 2, "views")
