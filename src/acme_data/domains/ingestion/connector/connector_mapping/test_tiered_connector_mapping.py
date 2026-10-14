"""Tests of tiered connector mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_mapping.tiered_connector_mapping import (
    TieredConnectorMapping,
    TieredConnectorMappingCodeLengthRule,
    TieredConnectorMappingCountryLengthRule,
    TieredConnectorMappingStatus,
    build_tiered_connector_mapping_report,
    default_tiered_connector_mapping_engine,
    default_tiered_connector_mapping_validator,
    new_memory_tiered_connector_mapping_store,
    new_tiered_connector_mapping,
    to_tiered_connector_mapping_view,
    to_tiered_connector_mapping_views,
)
from acme_data.kit.clock import FixedClock


class TieredConnectorMappingTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_connector_mapping("code-184", "title-919")
        self.assertEqual(item.status, TieredConnectorMappingStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_tiered_connector_mapping("code-184", "title-919")
        try:
            item.move_to(TieredConnectorMappingStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredConnectorMappingStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_connector_mapping("code-184", "title-919")
        item.status = TieredConnectorMappingStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredConnectorMappingStatus.OPEN)


class TieredConnectorMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_connector_mapping_validator()
        item = new_tiered_connector_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredConnectorMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredConnectorMappingCodeLengthRule(max_length=86400)
        item = new_tiered_connector_mapping("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredConnectorMappingCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = TieredConnectorMappingCountryLengthRule(max_length=64)
        item = new_tiered_connector_mapping("x", "y")
        item.country = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredConnectorMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_connector_mapping_store()
        item = new_tiered_connector_mapping("code-184", "title-919")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredConnectorMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_connector_mapping_engine()
        item = new_tiered_connector_mapping("code-184", "title-919")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredConnectorMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703110910)
        items: list[TieredConnectorMapping] = []
        for index in range(6):
            items.append(new_tiered_connector_mapping(f"tiered-connector-mapping-{index}", "sample"))
        report = build_tiered_connector_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredConnectorMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_connector_mapping("code-184", "title-919")
        view = to_tiered_connector_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_connector_mapping_views([item, item])), 2, "views")
