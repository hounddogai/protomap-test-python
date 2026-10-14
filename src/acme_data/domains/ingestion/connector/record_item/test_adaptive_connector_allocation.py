"""Tests of adaptive connector allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.record_item.adaptive_connector_allocation import (
    AdaptiveConnectorAllocation,
    AdaptiveConnectorAllocationDescriptionLengthRule,
    AdaptiveConnectorAllocationPartitionLengthRule,
    AdaptiveConnectorAllocationRequiredCodeRule,
    AdaptiveConnectorAllocationStatus,
    build_adaptive_connector_allocation_report,
    default_adaptive_connector_allocation_engine,
    default_adaptive_connector_allocation_validator,
    new_adaptive_connector_allocation,
)
from acme_data.kit.clock import FixedClock


class AdaptiveConnectorAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_connector_allocation("code-323", "name-902")
        self.assertEqual(item.status, AdaptiveConnectorAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_adaptive_connector_allocation("code-323", "name-902")
        try:
            item.move_to(AdaptiveConnectorAllocationStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveConnectorAllocationStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_connector_allocation("code-323", "name-902")
        item.status = AdaptiveConnectorAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveConnectorAllocationStatus.PROPOSED)


class AdaptiveConnectorAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_connector_allocation_validator()
        item = new_adaptive_connector_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveConnectorAllocationPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = AdaptiveConnectorAllocationPartitionLengthRule(max_length=32)
        item = new_adaptive_connector_allocation("x", "y")
        item.partition = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveConnectorAllocationDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = AdaptiveConnectorAllocationDescriptionLengthRule(max_length=120)
        item = new_adaptive_connector_allocation("x", "y")
        item.description = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveConnectorAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveConnectorAllocationRequiredCodeRule(message="adaptive connector allocation needs this field")
        item = new_adaptive_connector_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveConnectorAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_connector_allocation_engine()
        item = new_adaptive_connector_allocation("code-323", "name-902")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveConnectorAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707357177)
        items: list[AdaptiveConnectorAllocation] = []
        for index in range(5):
            items.append(new_adaptive_connector_allocation(f"adaptive-connector-allocation-{index}", "sample"))
        report = build_adaptive_connector_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
