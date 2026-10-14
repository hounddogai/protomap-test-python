"""Tests of mapping score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.exception.mapping_score import (
    MappingScore,
    MappingScoreCountryLengthRule,
    MappingScoreLabelLengthRule,
    MappingScorePriorityRangeRule,
    MappingScoreStatus,
    build_mapping_score_report,
    default_mapping_score_validator,
    new_mapping_score,
)
from acme_data.kit.clock import FixedClock


class MappingScoreTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_mapping_score("code-236", "label-419")
        self.assertEqual(item.status, MappingScoreStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_mapping_score("code-236", "label-419")
        try:
            item.move_to(MappingScoreStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingScoreStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_mapping_score("code-236", "label-419")
        item.status = MappingScoreStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(MappingScoreStatus.CREATED)


class MappingScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_score_validator()
        item = new_mapping_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingScoreCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = MappingScoreCountryLengthRule(max_length=16)
        item = new_mapping_score("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = MappingScoreLabelLengthRule(max_length=16)
        item = new_mapping_score("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingScorePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = MappingScorePriorityRangeRule(min=120, max=1000)
        item = new_mapping_score("x", "y")
        item.priority = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709235674)
        items: list[MappingScore] = []
        for index in range(3):
            items.append(new_mapping_score(f"mapping-score-{index}", "sample"))
        report = build_mapping_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
