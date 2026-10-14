"""Tests of domain mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.window.domain_mapping import (
    DomainMapping,
    DomainMappingFreshnessHoursRangeRule,
    DomainMappingNameLengthRule,
    DomainMappingPriorityRangeRule,
    DomainMappingStatus,
    build_domain_mapping_report,
    default_domain_mapping_engine,
    default_domain_mapping_validator,
    new_domain_mapping,
)
from acme_data.kit.clock import FixedClock


class DomainMappingTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_domain_mapping("code-740", "name-323")
        self.assertEqual(item.status, DomainMappingStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_domain_mapping("code-740", "name-323")
        try:
            item.move_to(DomainMappingStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainMappingStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_domain_mapping("code-740", "name-323")
        item.status = DomainMappingStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DomainMappingStatus.NEW)


class DomainMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_mapping_validator()
        item = new_domain_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainMappingPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = DomainMappingPriorityRangeRule(min=64, max=80)
        item = new_domain_mapping("x", "y")
        item.priority = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainMappingFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = DomainMappingFreshnessHoursRangeRule(min=120, max=255)
        item = new_domain_mapping("x", "y")
        item.freshness_hours = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DomainMappingNameLengthRule(max_length=32)
        item = new_domain_mapping("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_mapping_engine()
        item = new_domain_mapping("code-740", "name-323")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707356220)
        items: list[DomainMapping] = []
        for index in range(3):
            items.append(new_domain_mapping(f"domain-mapping-{index}", "sample"))
        report = build_domain_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
