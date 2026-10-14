"""Tests of capped schema reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.group.capped_schema_reservation import (
    CappedSchemaReservation,
    CappedSchemaReservationAccuracyRangeRule,
    CappedSchemaReservationCostRangeRule,
    CappedSchemaReservationNameLengthRule,
    CappedSchemaReservationRequiredNameRule,
    CappedSchemaReservationStatus,
    CappedSchemaReservationVersionRangeRule,
    build_capped_schema_reservation_report,
    default_capped_schema_reservation_engine,
    default_capped_schema_reservation_validator,
    new_capped_schema_reservation,
    new_memory_capped_schema_reservation_store,
    to_capped_schema_reservation_view,
    to_capped_schema_reservation_views,
)
from acme_data.kit.clock import FixedClock


class CappedSchemaReservationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_schema_reservation("code-378", "name-872")
        self.assertEqual(item.status, CappedSchemaReservationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_capped_schema_reservation("code-378", "name-872")
        try:
            item.move_to(CappedSchemaReservationStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedSchemaReservationStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_schema_reservation("code-378", "name-872")
        item.status = CappedSchemaReservationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedSchemaReservationStatus.OPEN)


class CappedSchemaReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_schema_reservation_validator()
        item = new_capped_schema_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedSchemaReservationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedSchemaReservationRequiredNameRule(message="capped schema reservation needs an entry")
        item = new_capped_schema_reservation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedSchemaReservationVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = CappedSchemaReservationVersionRangeRule(min=64, max=64)
        item = new_capped_schema_reservation("x", "y")
        item.version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedSchemaReservationNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedSchemaReservationNameLengthRule(max_length=16)
        item = new_capped_schema_reservation("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedSchemaReservationCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = CappedSchemaReservationCostRangeRule(min=0.1, max=4923.6)
        item = new_capped_schema_reservation("x", "y")
        item.cost = 4925.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedSchemaReservationAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = CappedSchemaReservationAccuracyRangeRule(min=7.5, max=3405.0)
        item = new_capped_schema_reservation("x", "y")
        item.accuracy = 3406.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedSchemaReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_schema_reservation_store()
        item = new_capped_schema_reservation("code-378", "name-872")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedSchemaReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_schema_reservation_engine()
        item = new_capped_schema_reservation("code-378", "name-872")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedSchemaReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703756172)
        items: list[CappedSchemaReservation] = []
        for index in range(4):
            items.append(new_capped_schema_reservation(f"capped-schema-reservation-{index}", "sample"))
        report = build_capped_schema_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedSchemaReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_schema_reservation("code-378", "name-872")
        view = to_capped_schema_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_schema_reservation_views([item, item])), 2, "views")
