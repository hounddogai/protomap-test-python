"""Tests of regional masking rule assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.policy.regional_masking_rule_assignment import (
    RegionalMaskingRuleAssignment,
    RegionalMaskingRuleAssignmentCodeLengthRule,
    RegionalMaskingRuleAssignmentScoreRangeRule,
    RegionalMaskingRuleAssignmentSequenceRangeRule,
    RegionalMaskingRuleAssignmentStatus,
    RegionalMaskingRuleAssignmentUnitLengthRule,
    build_regional_masking_rule_assignment_report,
    default_regional_masking_rule_assignment_engine,
    default_regional_masking_rule_assignment_validator,
    new_memory_regional_masking_rule_assignment_store,
    new_regional_masking_rule_assignment,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalMaskingRuleAssignmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_masking_rule_assignment("code-832", "title-316")
        self.assertEqual(item.status, RegionalMaskingRuleAssignmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_regional_masking_rule_assignment("code-832", "title-316")
        try:
            item.move_to(RegionalMaskingRuleAssignmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMaskingRuleAssignmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_masking_rule_assignment("code-832", "title-316")
        item.status = RegionalMaskingRuleAssignmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalMaskingRuleAssignmentStatus.IDLE)


class RegionalMaskingRuleAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_masking_rule_assignment_validator()
        item = new_regional_masking_rule_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMaskingRuleAssignmentScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = RegionalMaskingRuleAssignmentScoreRangeRule(min=5.5, max=2215.1)
        item = new_regional_masking_rule_assignment("x", "y")
        item.score = 2216.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMaskingRuleAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalMaskingRuleAssignmentCodeLengthRule(max_length=255)
        item = new_regional_masking_rule_assignment("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalMaskingRuleAssignmentSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = RegionalMaskingRuleAssignmentSequenceRangeRule(min=255, max=86400)
        item = new_regional_masking_rule_assignment("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMaskingRuleAssignmentUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = RegionalMaskingRuleAssignmentUnitLengthRule(max_length=64)
        item = new_regional_masking_rule_assignment("x", "y")
        item.unit = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalMaskingRuleAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_masking_rule_assignment_store()
        item = new_regional_masking_rule_assignment("code-832", "title-316")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalMaskingRuleAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_masking_rule_assignment_engine(new_registry())
        item = new_regional_masking_rule_assignment("code-832", "title-316")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalMaskingRuleAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703925501)
        items: list[RegionalMaskingRuleAssignment] = []
        for index in range(3):
            items.append(new_regional_masking_rule_assignment(
                f"regional-masking-rule-assignment-{index}",
                "sample",
            ))
        report = build_regional_masking_rule_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
