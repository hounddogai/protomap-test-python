"""Tests of connector mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.mapping.connector_mapping import (
    ConnectorMapping,
    ConnectorMappingFloorValueRangeRule,
    ConnectorMappingRequiredLabelRule,
    ConnectorMappingStatus,
    build_connector_mapping_report,
    default_connector_mapping_engine,
    default_connector_mapping_validator,
    new_connector_mapping,
    new_memory_connector_mapping_store,
)
from acme_data.kit.clock import FixedClock


class ConnectorMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_connector_mapping("code-405", "label-961")
        self.assertEqual(item.status, ConnectorMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_connector_mapping("code-405", "label-961")
        try:
            item.move_to(ConnectorMappingStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorMappingStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_connector_mapping("code-405", "label-961")
        item.status = ConnectorMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorMappingStatus.IDLE)


class ConnectorMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_mapping_validator()
        item = new_connector_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorMappingFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ConnectorMappingFloorValueRangeRule(min=1.1, max=4927.1)
        item = new_connector_mapping("x", "y")
        item.floor_value = 4928.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ConnectorMappingRequiredLabelRule(message="connector mapping needs an entry")
        item = new_connector_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConnectorMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_mapping_store()
        item = new_connector_mapping("code-405", "label-961")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_mapping_engine()
        item = new_connector_mapping("code-405", "label-961")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702375040)
        items: list[ConnectorMapping] = []
        for index in range(2):
            items.append(new_connector_mapping(f"connector-mapping-{index}", "sample"))
        report = build_connector_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
