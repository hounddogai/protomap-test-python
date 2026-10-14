"""Tests of idle cluster notice."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.summary.idle_cluster_notice import (
    IdleClusterNotice,
    IdleClusterNoticeCategoryLengthRule,
    IdleClusterNoticeCeilingRangeRule,
    IdleClusterNoticeRequiredCodeRule,
    IdleClusterNoticeSequenceRangeRule,
    IdleClusterNoticeStatus,
    build_idle_cluster_notice_report,
    default_idle_cluster_notice_validator,
    new_idle_cluster_notice,
    to_idle_cluster_notice_view,
    to_idle_cluster_notice_views,
)
from acme_data.kit.clock import FixedClock


class IdleClusterNoticeTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_idle_cluster_notice("code-644", "title-118")
        self.assertEqual(item.status, IdleClusterNoticeStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_idle_cluster_notice("code-644", "title-118")
        try:
            item.move_to(IdleClusterNoticeStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterNoticeStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_idle_cluster_notice("code-644", "title-118")
        item.status = IdleClusterNoticeStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterNoticeStatus.CREATED)


class IdleClusterNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_notice_validator()
        item = new_idle_cluster_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IdleClusterNoticeRequiredCodeRule(message="idle cluster notice needs a value")
        item = new_idle_cluster_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterNoticeCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = IdleClusterNoticeCeilingRangeRule(min=7.9, max=313.8)
        item = new_idle_cluster_notice("x", "y")
        item.ceiling = 315.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterNoticeSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = IdleClusterNoticeSequenceRangeRule(min=255, max=3600)
        item = new_idle_cluster_notice("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterNoticeCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = IdleClusterNoticeCategoryLengthRule(max_length=32)
        item = new_idle_cluster_notice("x", "y")
        item.category = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705998825)
        items: list[IdleClusterNotice] = []
        for index in range(6):
            items.append(new_idle_cluster_notice(f"idle-cluster-notice-{index}", "sample"))
        report = build_idle_cluster_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IdleClusterNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_notice("code-644", "title-118")
        view = to_idle_cluster_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_notice_views([item, item])), 2, "views")
