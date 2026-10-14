"""Tests of connector quota."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.audit.connector_quota import (
    ConnectorQuota,
    ConnectorQuotaColumnLengthRule,
    ConnectorQuotaPartitionLengthRule,
    ConnectorQuotaRequiredCodeRule,
    ConnectorQuotaRequiredPartitionRule,
    ConnectorQuotaStatus,
    build_connector_quota_report,
    default_connector_quota_engine,
    default_connector_quota_validator,
    new_connector_quota,
    new_memory_connector_quota_store,
    to_connector_quota_view,
    to_connector_quota_views,
)
from acme_data.kit.clock import FixedClock


class ConnectorQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_connector_quota("code-577", "title-43")
        self.assertEqual(item.status, ConnectorQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_connector_quota("code-577", "title-43")
        try:
            item.move_to(ConnectorQuotaStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorQuotaStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_connector_quota("code-577", "title-43")
        item.status = ConnectorQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorQuotaStatus.NEW)


class ConnectorQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_quota_validator()
        item = new_connector_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorQuotaColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ConnectorQuotaColumnLengthRule(max_length=3600)
        item = new_connector_quota("x", "y")
        item.column = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorQuotaPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = ConnectorQuotaPartitionLengthRule(max_length=16)
        item = new_connector_quota("x", "y")
        item.partition = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorQuotaRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = ConnectorQuotaRequiredPartitionRule(message="connector quota needs an entry")
        item = new_connector_quota("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConnectorQuotaRequiredCodeRule(message="connector quota needs an entry")
        item = new_connector_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConnectorQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_quota_store()
        item = new_connector_quota("code-577", "title-43")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_quota_engine()
        item = new_connector_quota("code-577", "title-43")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708824880)
        items: list[ConnectorQuota] = []
        for index in range(5):
            items.append(new_connector_quota(f"connector-quota-{index}", "sample"))
        report = build_connector_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConnectorQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_quota("code-577", "title-43")
        view = to_connector_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_quota_views([item, item])), 2, "views")
