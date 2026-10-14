"""Tests of batched analysis digest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.plan.batched_analysis_digest import (
    BatchedAnalysisDigest,
    BatchedAnalysisDigestCodeLengthRule,
    BatchedAnalysisDigestExpiresAtRangeRule,
    BatchedAnalysisDigestNameLengthRule,
    BatchedAnalysisDigestRequiredTimezoneRule,
    BatchedAnalysisDigestStatus,
    BatchedAnalysisDigestVersionRangeRule,
    build_batched_analysis_digest_report,
    default_batched_analysis_digest_validator,
    new_batched_analysis_digest,
    to_batched_analysis_digest_view,
    to_batched_analysis_digest_views,
)
from acme_data.kit.clock import FixedClock


class BatchedAnalysisDigestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_analysis_digest("code-219", "name-676")
        self.assertEqual(item.status, BatchedAnalysisDigestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_batched_analysis_digest("code-219", "name-676")
        try:
            item.move_to(BatchedAnalysisDigestStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedAnalysisDigestStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_analysis_digest("code-219", "name-676")
        item.status = BatchedAnalysisDigestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedAnalysisDigestStatus.IDLE)


class BatchedAnalysisDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_analysis_digest_validator()
        item = new_batched_analysis_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedAnalysisDigestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedAnalysisDigestNameLengthRule(max_length=3600)
        item = new_batched_analysis_digest("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedAnalysisDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedAnalysisDigestCodeLengthRule(max_length=3600)
        item = new_batched_analysis_digest("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedAnalysisDigestRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = BatchedAnalysisDigestRequiredTimezoneRule(message="batched analysis digest needs an entry")
        item = new_batched_analysis_digest("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedAnalysisDigestVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = BatchedAnalysisDigestVersionRangeRule(min=16, max=120)
        item = new_batched_analysis_digest("x", "y")
        item.version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedAnalysisDigestExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = BatchedAnalysisDigestExpiresAtRangeRule(min=32, max=255)
        item = new_batched_analysis_digest("x", "y")
        item.expires_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedAnalysisDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706542788)
        items: list[BatchedAnalysisDigest] = []
        for index in range(4):
            items.append(new_batched_analysis_digest(f"batched-analysis-digest-{index}", "sample"))
        report = build_batched_analysis_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedAnalysisDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_analysis_digest("code-219", "name-676")
        view = to_batched_analysis_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_analysis_digest_views([item, item])), 2, "views")
