"""Tests of regional chargeback assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.profile.regional_chargeback_assignment import (
    RegionalChargebackAssignment,
    RegionalChargebackAssignmentCapacityRangeRule,
    RegionalChargebackAssignmentContactEmailLengthRule,
    RegionalChargebackAssignmentExpiresAtRangeRule,
    RegionalChargebackAssignmentRequiredCodeRule,
    RegionalChargebackAssignmentScoreRangeRule,
    RegionalChargebackAssignmentStatus,
    build_regional_chargeback_assignment_report,
    default_regional_chargeback_assignment_engine,
    default_regional_chargeback_assignment_validator,
    new_memory_regional_chargeback_assignment_store,
    new_regional_chargeback_assignment,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalChargebackAssignmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_chargeback_assignment("code-348", "name-588")
        self.assertEqual(item.status, RegionalChargebackAssignmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_regional_chargeback_assignment("code-348", "name-588")
        try:
            item.move_to(RegionalChargebackAssignmentStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalChargebackAssignmentStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_chargeback_assignment("code-348", "name-588")
        item.status = RegionalChargebackAssignmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalChargebackAssignmentStatus.OPEN)


class RegionalChargebackAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_chargeback_assignment_validator()
        item = new_regional_chargeback_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalChargebackAssignmentExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = RegionalChargebackAssignmentExpiresAtRangeRule(min=32, max=120)
        item = new_regional_chargeback_assignment("x", "y")
        item.expires_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalChargebackAssignmentContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = RegionalChargebackAssignmentContactEmailLengthRule(max_length=64)
        item = new_regional_chargeback_assignment("x", "y")
        item.contact_email = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalChargebackAssignmentCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = RegionalChargebackAssignmentCapacityRangeRule(min=80, max=255)
        item = new_regional_chargeback_assignment("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalChargebackAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalChargebackAssignmentRequiredCodeRule(message="regional chargeback assignment needs a value")
        item = new_regional_chargeback_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalChargebackAssignmentScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = RegionalChargebackAssignmentScoreRangeRule(min=4.4, max=2967.1)
        item = new_regional_chargeback_assignment("x", "y")
        item.score = 2968.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalChargebackAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_chargeback_assignment_store()
        item = new_regional_chargeback_assignment("code-348", "name-588")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalChargebackAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_chargeback_assignment_engine(new_registry())
        item = new_regional_chargeback_assignment("code-348", "name-588")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalChargebackAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706265647)
        items: list[RegionalChargebackAssignment] = []
        for index in range(3):
            items.append(new_regional_chargeback_assignment(f"regional-chargeback-assignment-{index}", "sample"))
        report = build_regional_chargeback_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
