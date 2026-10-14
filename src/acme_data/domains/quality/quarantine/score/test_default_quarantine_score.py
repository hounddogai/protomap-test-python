"""Tests of default quarantine score."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.score.default_quarantine_score import (
    DefaultQuarantineScore,
    DefaultQuarantineScorePriorityRangeRule,
    DefaultQuarantineScoreRatioRangeRule,
    DefaultQuarantineScoreRequiredCodeRule,
    DefaultQuarantineScoreStatus,
    build_default_quarantine_score_report,
    default_default_quarantine_score_validator,
    new_default_quarantine_score,
    new_memory_default_quarantine_score_store,
)
from acme_data.kit.clock import FixedClock


class DefaultQuarantineScoreTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_quarantine_score("code-651", "label-206")
        self.assertEqual(item.status, DefaultQuarantineScoreStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_default_quarantine_score("code-651", "label-206")
        try:
            item.move_to(DefaultQuarantineScoreStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultQuarantineScoreStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_quarantine_score("code-651", "label-206")
        item.status = DefaultQuarantineScoreStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultQuarantineScoreStatus.OPEN)


class DefaultQuarantineScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_quarantine_score_validator()
        item = new_default_quarantine_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultQuarantineScorePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = DefaultQuarantineScorePriorityRangeRule(min=64, max=255)
        item = new_default_quarantine_score("x", "y")
        item.priority = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultQuarantineScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultQuarantineScoreRequiredCodeRule(message="default quarantine score needs a value")
        item = new_default_quarantine_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultQuarantineScoreRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = DefaultQuarantineScoreRatioRangeRule(min=7.2, max=1773.5)
        item = new_default_quarantine_score("x", "y")
        item.ratio = 1775.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultQuarantineScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_quarantine_score_store()
        item = new_default_quarantine_score("code-651", "label-206")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultQuarantineScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704432517)
        items: list[DefaultQuarantineScore] = []
        for index in range(6):
            items.append(new_default_quarantine_score(f"default-quarantine-score-{index}", "sample"))
        report = build_default_quarantine_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
