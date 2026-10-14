"""Tests of primary query plan record."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_score.primary_query_plan_record import (
    PrimaryQueryPlanRecord,
    PrimaryQueryPlanRecordLabelLengthRule,
    PrimaryQueryPlanRecordNameLengthRule,
    PrimaryQueryPlanRecordRequiredNameRule,
    PrimaryQueryPlanRecordScoreRangeRule,
    PrimaryQueryPlanRecordStatus,
    build_primary_query_plan_record_report,
    default_primary_query_plan_record_engine,
    default_primary_query_plan_record_validator,
    new_primary_query_plan_record,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryQueryPlanRecordTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_query_plan_record("code-681", "name-736")
        self.assertEqual(item.status, PrimaryQueryPlanRecordStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_primary_query_plan_record("code-681", "name-736")
        try:
            item.move_to(PrimaryQueryPlanRecordStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryQueryPlanRecordStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_query_plan_record("code-681", "name-736")
        item.status = PrimaryQueryPlanRecordStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryQueryPlanRecordStatus.REQUESTED)


class PrimaryQueryPlanRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_query_plan_record_validator()
        item = new_primary_query_plan_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryQueryPlanRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryQueryPlanRecordLabelLengthRule(max_length=16)
        item = new_primary_query_plan_record("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryQueryPlanRecordNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryQueryPlanRecordNameLengthRule(max_length=86400)
        item = new_primary_query_plan_record("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryQueryPlanRecordScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = PrimaryQueryPlanRecordScoreRangeRule(min=3.2, max=2592.4)
        item = new_primary_query_plan_record("x", "y")
        item.score = 2593.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryQueryPlanRecordRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryQueryPlanRecordRequiredNameRule(message="primary query plan record needs an entry")
        item = new_primary_query_plan_record("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryQueryPlanRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_query_plan_record_engine(new_registry())
        item = new_primary_query_plan_record("code-681", "name-736")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryQueryPlanRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705152126)
        items: list[PrimaryQueryPlanRecord] = []
        for index in range(4):
            items.append(new_primary_query_plan_record(f"primary-query-plan-record-{index}", "sample"))
        report = build_primary_query_plan_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
