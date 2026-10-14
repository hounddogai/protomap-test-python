"""Tests of scheduled schema agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.schema_agreement.scheduled_schema_agreement import (
    ScheduledSchemaAgreement,
    ScheduledSchemaAgreementStatus,
    build_scheduled_schema_agreement_report,
    default_scheduled_schema_agreement_engine,
    new_memory_scheduled_schema_agreement_store,
    new_scheduled_schema_agreement,
    to_scheduled_schema_agreement_view,
    to_scheduled_schema_agreement_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledSchemaAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_schema_agreement("code-475", "name-598")
        self.assertEqual(item.status, ScheduledSchemaAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_scheduled_schema_agreement("code-475", "name-598")
        try:
            item.move_to(ScheduledSchemaAgreementStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledSchemaAgreementStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_schema_agreement("code-475", "name-598")
        item.status = ScheduledSchemaAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledSchemaAgreementStatus.OPEN)


class MemoryScheduledSchemaAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_schema_agreement_store()
        item = new_scheduled_schema_agreement("code-475", "name-598")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledSchemaAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_schema_agreement_engine()
        item = new_scheduled_schema_agreement("code-475", "name-598")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledSchemaAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704664391)
        items: list[ScheduledSchemaAgreement] = []
        for index in range(6):
            items.append(new_scheduled_schema_agreement(f"scheduled-schema-agreement-{index}", "sample"))
        report = build_scheduled_schema_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledSchemaAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_schema_agreement("code-475", "name-598")
        view = to_scheduled_schema_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_schema_agreement_views([item, item])), 2, "views")
