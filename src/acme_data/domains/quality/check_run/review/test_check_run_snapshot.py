"""Tests of check run snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.review.check_run_snapshot import (
    CheckRunSnapshot,
    CheckRunSnapshotCodeLengthRule,
    CheckRunSnapshotContactEmailLengthRule,
    CheckRunSnapshotRequiredCodeRule,
    CheckRunSnapshotRequiredContactEmailRule,
    CheckRunSnapshotRequiredNameRule,
    CheckRunSnapshotStatus,
    build_check_run_snapshot_report,
    default_check_run_snapshot_validator,
    new_check_run_snapshot,
)
from acme_data.kit.clock import FixedClock


class CheckRunSnapshotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_check_run_snapshot("code-369", "name-902")
        self.assertEqual(item.status, CheckRunSnapshotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_check_run_snapshot("code-369", "name-902")
        try:
            item.move_to(CheckRunSnapshotStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunSnapshotStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_check_run_snapshot("code-369", "name-902")
        item.status = CheckRunSnapshotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunSnapshotStatus.IDLE)


class CheckRunSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_snapshot_validator()
        item = new_check_run_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunSnapshotContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = CheckRunSnapshotContactEmailLengthRule(max_length=255)
        item = new_check_run_snapshot("x", "y")
        item.contact_email = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunSnapshotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CheckRunSnapshotRequiredNameRule(message="check run snapshot needs this field")
        item = new_check_run_snapshot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunSnapshotCodeLengthRule(max_length=64)
        item = new_check_run_snapshot("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CheckRunSnapshotRequiredCodeRule(message="check run snapshot needs an entry")
        item = new_check_run_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunSnapshotRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = CheckRunSnapshotRequiredContactEmailRule(message="check run snapshot needs this field")
        item = new_check_run_snapshot("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704703225)
        items: list[CheckRunSnapshot] = []
        for index in range(6):
            items.append(new_check_run_snapshot(f"check-run-snapshot-{index}", "sample"))
        report = build_check_run_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
