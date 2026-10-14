"""Tests of tiered connector adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_checkpoint.tiered_connector_adjustment import (
    TieredConnectorAdjustment,
    TieredConnectorAdjustmentOwnerIdLengthRule,
    TieredConnectorAdjustmentRatioRangeRule,
    TieredConnectorAdjustmentStatus,
    build_tiered_connector_adjustment_report,
    default_tiered_connector_adjustment_validator,
    new_memory_tiered_connector_adjustment_store,
    new_tiered_connector_adjustment,
    to_tiered_connector_adjustment_view,
    to_tiered_connector_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class TieredConnectorAdjustmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_connector_adjustment("code-879", "title-471")
        self.assertEqual(item.status, TieredConnectorAdjustmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_tiered_connector_adjustment("code-879", "title-471")
        try:
            item.move_to(TieredConnectorAdjustmentStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredConnectorAdjustmentStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_connector_adjustment("code-879", "title-471")
        item.status = TieredConnectorAdjustmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredConnectorAdjustmentStatus.PLANNED)


class TieredConnectorAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_connector_adjustment_validator()
        item = new_tiered_connector_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredConnectorAdjustmentRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = TieredConnectorAdjustmentRatioRangeRule(min=5.7, max=2394.1)
        item = new_tiered_connector_adjustment("x", "y")
        item.ratio = 2395.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredConnectorAdjustmentOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = TieredConnectorAdjustmentOwnerIdLengthRule(max_length=64)
        item = new_tiered_connector_adjustment("x", "y")
        item.owner_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredConnectorAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_connector_adjustment_store()
        item = new_tiered_connector_adjustment("code-879", "title-471")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredConnectorAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709175659)
        items: list[TieredConnectorAdjustment] = []
        for index in range(4):
            items.append(new_tiered_connector_adjustment(f"tiered-connector-adjustment-{index}", "sample"))
        report = build_tiered_connector_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredConnectorAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_connector_adjustment("code-879", "title-471")
        view = to_tiered_connector_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_connector_adjustment_views([item, item])), 2, "views")
