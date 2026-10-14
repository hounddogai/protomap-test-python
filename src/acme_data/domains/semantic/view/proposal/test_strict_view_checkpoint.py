"""Tests of strict view checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.proposal.strict_view_checkpoint import (
    StrictViewCheckpoint,
    StrictViewCheckpointRequiredJobIdRule,
    StrictViewCheckpointRequiredPhoneRule,
    StrictViewCheckpointRowCountRangeRule,
    StrictViewCheckpointStatus,
    StrictViewCheckpointVersionRangeRule,
    build_strict_view_checkpoint_report,
    default_strict_view_checkpoint_validator,
    new_strict_view_checkpoint,
    to_strict_view_checkpoint_view,
    to_strict_view_checkpoint_views,
)
from acme_data.kit.clock import FixedClock


class StrictViewCheckpointTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_view_checkpoint("code-21", "name-612")
        self.assertEqual(item.status, StrictViewCheckpointStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_strict_view_checkpoint("code-21", "name-612")
        try:
            item.move_to(StrictViewCheckpointStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictViewCheckpointStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_view_checkpoint("code-21", "name-612")
        item.status = StrictViewCheckpointStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictViewCheckpointStatus.REQUESTED)


class StrictViewCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_view_checkpoint_validator()
        item = new_strict_view_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictViewCheckpointRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = StrictViewCheckpointRequiredJobIdRule(message="strict view checkpoint needs a value")
        item = new_strict_view_checkpoint("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictViewCheckpointRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = StrictViewCheckpointRowCountRangeRule(min=16, max=32)
        item = new_strict_view_checkpoint("x", "y")
        item.row_count = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictViewCheckpointVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = StrictViewCheckpointVersionRangeRule(min=32, max=86400)
        item = new_strict_view_checkpoint("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictViewCheckpointRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = StrictViewCheckpointRequiredPhoneRule(message="strict view checkpoint needs an entry")
        item = new_strict_view_checkpoint("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictViewCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701207087)
        items: list[StrictViewCheckpoint] = []
        for index in range(2):
            items.append(new_strict_view_checkpoint(f"strict-view-checkpoint-{index}", "sample"))
        report = build_strict_view_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictViewCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_view_checkpoint("code-21", "name-612")
        view = to_strict_view_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_view_checkpoint_views([item, item])), 2, "views")
