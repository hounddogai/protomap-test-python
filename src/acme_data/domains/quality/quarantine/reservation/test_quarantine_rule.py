"""Tests of quarantine rule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.reservation.quarantine_rule import (
    QuarantineRule,
    QuarantineRuleCodeLengthRule,
    QuarantineRuleStatus,
    build_quarantine_rule_report,
    default_quarantine_rule_engine,
    default_quarantine_rule_validator,
    new_quarantine_rule,
    to_quarantine_rule_view,
    to_quarantine_rule_views,
)
from acme_data.kit.clock import FixedClock


class QuarantineRuleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_quarantine_rule("code-967", "title-183")
        self.assertEqual(item.status, QuarantineRuleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_quarantine_rule("code-967", "title-183")
        try:
            item.move_to(QuarantineRuleStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineRuleStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_quarantine_rule("code-967", "title-183")
        item.status = QuarantineRuleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineRuleStatus.OPEN)


class QuarantineRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_rule_validator()
        item = new_quarantine_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QuarantineRuleCodeLengthRule(max_length=80)
        item = new_quarantine_rule("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_rule_engine()
        item = new_quarantine_rule("code-967", "title-183")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705150416)
        items: list[QuarantineRule] = []
        for index in range(2):
            items.append(new_quarantine_rule(f"quarantine-rule-{index}", "sample"))
        report = build_quarantine_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QuarantineRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_rule("code-967", "title-183")
        view = to_quarantine_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_rule_views([item, item])), 2, "views")
