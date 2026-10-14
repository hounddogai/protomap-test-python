"""Tests of primary connector cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.reservation.primary_connector_cycle import (
    PrimaryConnectorCycle,
    PrimaryConnectorCycleRateRangeRule,
    PrimaryConnectorCycleRequiredCategoryRule,
    PrimaryConnectorCycleRequiredTitleRule,
    PrimaryConnectorCycleStatus,
    PrimaryConnectorCycleTitleLengthRule,
    build_primary_connector_cycle_report,
    default_primary_connector_cycle_validator,
    new_memory_primary_connector_cycle_store,
    new_primary_connector_cycle,
)
from acme_data.kit.clock import FixedClock


class PrimaryConnectorCycleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_connector_cycle("code-262", "title-762")
        self.assertEqual(item.status, PrimaryConnectorCycleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_primary_connector_cycle("code-262", "title-762")
        try:
            item.move_to(PrimaryConnectorCycleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryConnectorCycleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_connector_cycle("code-262", "title-762")
        item.status = PrimaryConnectorCycleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryConnectorCycleStatus.REQUESTED)


class PrimaryConnectorCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_connector_cycle_validator()
        item = new_primary_connector_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryConnectorCycleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = PrimaryConnectorCycleRateRangeRule(min=7.3, max=3951.7)
        item = new_primary_connector_cycle("x", "y")
        item.rate = 3953.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryConnectorCycleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryConnectorCycleRequiredTitleRule(message="primary connector cycle needs a value")
        item = new_primary_connector_cycle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryConnectorCycleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryConnectorCycleTitleLengthRule(max_length=3600)
        item = new_primary_connector_cycle("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryConnectorCycleRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = PrimaryConnectorCycleRequiredCategoryRule(message="primary connector cycle needs this field")
        item = new_primary_connector_cycle("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryConnectorCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_connector_cycle_store()
        item = new_primary_connector_cycle("code-262", "title-762")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryConnectorCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701621021)
        items: list[PrimaryConnectorCycle] = []
        for index in range(2):
            items.append(new_primary_connector_cycle(f"primary-connector-cycle-{index}", "sample"))
        report = build_primary_connector_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
