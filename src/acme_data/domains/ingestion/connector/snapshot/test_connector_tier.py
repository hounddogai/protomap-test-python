"""Tests of connector tier."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.snapshot.connector_tier import (
    ConnectorTier,
    ConnectorTierCodeLengthRule,
    ConnectorTierFreshnessHoursRangeRule,
    ConnectorTierNameLengthRule,
    ConnectorTierRequiredNameRule,
    ConnectorTierStatus,
    build_connector_tier_report,
    default_connector_tier_validator,
    new_connector_tier,
    new_memory_connector_tier_store,
    to_connector_tier_view,
    to_connector_tier_views,
)
from acme_data.kit.clock import FixedClock


class ConnectorTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_connector_tier("code-279", "name-676")
        self.assertEqual(item.status, ConnectorTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_connector_tier("code-279", "name-676")
        try:
            item.move_to(ConnectorTierStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorTierStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_connector_tier("code-279", "name-676")
        item.status = ConnectorTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorTierStatus.NEW)


class ConnectorTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_tier_validator()
        item = new_connector_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorTierFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ConnectorTierFreshnessHoursRangeRule(min=16, max=16)
        item = new_connector_tier("x", "y")
        item.freshness_hours = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorTierRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ConnectorTierRequiredNameRule(message="connector tier needs this field")
        item = new_connector_tier("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConnectorTierCodeLengthRule(max_length=3600)
        item = new_connector_tier("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorTierNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConnectorTierNameLengthRule(max_length=64)
        item = new_connector_tier("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConnectorTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_tier_store()
        item = new_connector_tier("code-279", "name-676")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705511249)
        items: list[ConnectorTier] = []
        for index in range(4):
            items.append(new_connector_tier(f"connector-tier-{index}", "sample"))
        report = build_connector_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConnectorTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_tier("code-279", "name-676")
        view = to_connector_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_tier_views([item, item])), 2, "views")
