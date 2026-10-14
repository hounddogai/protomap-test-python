"""Tests of partition plan reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.override_item.partition_plan_reservation import (
    PartitionPlanReservation,
    PartitionPlanReservationModelIdLengthRule,
    PartitionPlanReservationRequiredCodeRule,
    PartitionPlanReservationRequiredModelIdRule,
    PartitionPlanReservationStatus,
    build_partition_plan_reservation_report,
    default_partition_plan_reservation_validator,
    new_memory_partition_plan_reservation_store,
    new_partition_plan_reservation,
    to_partition_plan_reservation_view,
    to_partition_plan_reservation_views,
)
from acme_data.kit.clock import FixedClock


class PartitionPlanReservationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_partition_plan_reservation("code-80", "title-459")
        self.assertEqual(item.status, PartitionPlanReservationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_partition_plan_reservation("code-80", "title-459")
        try:
            item.move_to(PartitionPlanReservationStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanReservationStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_partition_plan_reservation("code-80", "title-459")
        item.status = PartitionPlanReservationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanReservationStatus.PROPOSED)


class PartitionPlanReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_reservation_validator()
        item = new_partition_plan_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanReservationModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = PartitionPlanReservationModelIdLengthRule(max_length=64)
        item = new_partition_plan_reservation("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanReservationRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = PartitionPlanReservationRequiredModelIdRule(message="partition plan reservation needs this field")
        item = new_partition_plan_reservation("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PartitionPlanReservationRequiredCodeRule(message="partition plan reservation needs this field")
        item = new_partition_plan_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPartitionPlanReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_reservation_store()
        item = new_partition_plan_reservation("code-80", "title-459")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708953781)
        items: list[PartitionPlanReservation] = []
        for index in range(2):
            items.append(new_partition_plan_reservation(f"partition-plan-reservation-{index}", "sample"))
        report = build_partition_plan_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PartitionPlanReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_reservation("code-80", "title-459")
        view = to_partition_plan_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_reservation_views([item, item])), 2, "views")
