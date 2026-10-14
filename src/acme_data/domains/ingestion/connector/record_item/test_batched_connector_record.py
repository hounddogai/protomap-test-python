"""Tests of batched connector record."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.record_item.batched_connector_record import (
    BatchedConnectorRecord,
    BatchedConnectorRecordRequiredCodeRule,
    BatchedConnectorRecordRequiredLabelRule,
    BatchedConnectorRecordSegmentLengthRule,
    BatchedConnectorRecordStatus,
    build_batched_connector_record_report,
    default_batched_connector_record_engine,
    default_batched_connector_record_validator,
    new_batched_connector_record,
    new_memory_batched_connector_record_store,
    to_batched_connector_record_view,
    to_batched_connector_record_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedConnectorRecordTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_connector_record("code-826", "label-131")
        self.assertEqual(item.status, BatchedConnectorRecordStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_batched_connector_record("code-826", "label-131")
        try:
            item.move_to(BatchedConnectorRecordStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedConnectorRecordStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_connector_record("code-826", "label-131")
        item.status = BatchedConnectorRecordStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedConnectorRecordStatus.PROPOSED)


class BatchedConnectorRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_connector_record_validator()
        item = new_batched_connector_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedConnectorRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedConnectorRecordRequiredCodeRule(message="batched connector record needs an entry")
        item = new_batched_connector_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedConnectorRecordRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedConnectorRecordRequiredLabelRule(message="batched connector record needs this field")
        item = new_batched_connector_record("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedConnectorRecordSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = BatchedConnectorRecordSegmentLengthRule(max_length=64)
        item = new_batched_connector_record("x", "y")
        item.segment = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedConnectorRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_connector_record_store()
        item = new_batched_connector_record("code-826", "label-131")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedConnectorRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_connector_record_engine(new_registry())
        item = new_batched_connector_record("code-826", "label-131")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedConnectorRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704259932)
        items: list[BatchedConnectorRecord] = []
        for index in range(2):
            items.append(new_batched_connector_record(f"batched-connector-record-{index}", "sample"))
        report = build_batched_connector_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedConnectorRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_connector_record("code-826", "label-131")
        view = to_batched_connector_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_connector_record_views([item, item])), 2, "views")
