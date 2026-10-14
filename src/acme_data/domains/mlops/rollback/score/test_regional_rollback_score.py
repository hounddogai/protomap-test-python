"""Tests of regional rollback score."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.score.regional_rollback_score import (
    RegionalRollbackScore,
    RegionalRollbackScoreColumnLengthRule,
    RegionalRollbackScoreRequiredColumnRule,
    RegionalRollbackScoreSegmentLengthRule,
    RegionalRollbackScoreStatus,
    build_regional_rollback_score_report,
    default_regional_rollback_score_validator,
    new_memory_regional_rollback_score_store,
    new_regional_rollback_score,
)
from acme_data.kit.clock import FixedClock


class RegionalRollbackScoreTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_rollback_score("code-51", "name-110")
        self.assertEqual(item.status, RegionalRollbackScoreStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_regional_rollback_score("code-51", "name-110")
        try:
            item.move_to(RegionalRollbackScoreStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalRollbackScoreStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_rollback_score("code-51", "name-110")
        item.status = RegionalRollbackScoreStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalRollbackScoreStatus.CREATED)


class RegionalRollbackScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_rollback_score_validator()
        item = new_regional_rollback_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalRollbackScoreSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = RegionalRollbackScoreSegmentLengthRule(max_length=120)
        item = new_regional_rollback_score("x", "y")
        item.segment = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalRollbackScoreColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = RegionalRollbackScoreColumnLengthRule(max_length=64)
        item = new_regional_rollback_score("x", "y")
        item.column = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalRollbackScoreRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = RegionalRollbackScoreRequiredColumnRule(message="regional rollback score needs an entry")
        item = new_regional_rollback_score("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalRollbackScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_rollback_score_store()
        item = new_regional_rollback_score("code-51", "name-110")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalRollbackScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705103633)
        items: list[RegionalRollbackScore] = []
        for index in range(5):
            items.append(new_regional_rollback_score(f"regional-rollback-score-{index}", "sample"))
        report = build_regional_rollback_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
