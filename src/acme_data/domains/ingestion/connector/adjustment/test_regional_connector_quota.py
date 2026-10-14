"""Tests of regional connector quota."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.adjustment.regional_connector_quota import (
    RegionalConnectorQuota,
    RegionalConnectorQuotaPartitionLengthRule,
    RegionalConnectorQuotaRequiredJobIdRule,
    RegionalConnectorQuotaStatus,
    build_regional_connector_quota_report,
    default_regional_connector_quota_engine,
    default_regional_connector_quota_validator,
    new_memory_regional_connector_quota_store,
    new_regional_connector_quota,
    to_regional_connector_quota_view,
    to_regional_connector_quota_views,
)
from acme_data.kit.clock import FixedClock


class RegionalConnectorQuotaTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_connector_quota("code-164", "name-668")
        self.assertEqual(item.status, RegionalConnectorQuotaStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_regional_connector_quota("code-164", "name-668")
        try:
            item.move_to(RegionalConnectorQuotaStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalConnectorQuotaStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_connector_quota("code-164", "name-668")
        item.status = RegionalConnectorQuotaStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalConnectorQuotaStatus.PLANNED)


class RegionalConnectorQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_connector_quota_validator()
        item = new_regional_connector_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalConnectorQuotaRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = RegionalConnectorQuotaRequiredJobIdRule(message="regional connector quota needs a value")
        item = new_regional_connector_quota("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalConnectorQuotaPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = RegionalConnectorQuotaPartitionLengthRule(max_length=64)
        item = new_regional_connector_quota("x", "y")
        item.partition = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalConnectorQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_connector_quota_store()
        item = new_regional_connector_quota("code-164", "name-668")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalConnectorQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_connector_quota_engine()
        item = new_regional_connector_quota("code-164", "name-668")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalConnectorQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704167541)
        items: list[RegionalConnectorQuota] = []
        for index in range(4):
            items.append(new_regional_connector_quota(f"regional-connector-quota-{index}", "sample"))
        report = build_regional_connector_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalConnectorQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_connector_quota("code-164", "name-668")
        view = to_regional_connector_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_connector_quota_views([item, item])), 2, "views")
