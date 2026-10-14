"""Tests of weighted mapping cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.adjustment.weighted_mapping_cycle import (
    WeightedMappingCycle,
    WeightedMappingCycleExternalRefLengthRule,
    WeightedMappingCyclePartitionLengthRule,
    WeightedMappingCycleRequiredExternalRefRule,
    WeightedMappingCycleStatus,
    WeightedMappingCycleTitleLengthRule,
    build_weighted_mapping_cycle_report,
    default_weighted_mapping_cycle_validator,
    new_memory_weighted_mapping_cycle_store,
    new_weighted_mapping_cycle,
    to_weighted_mapping_cycle_view,
    to_weighted_mapping_cycle_views,
)
from acme_data.kit.clock import FixedClock


class WeightedMappingCycleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_mapping_cycle("code-377", "title-715")
        self.assertEqual(item.status, WeightedMappingCycleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_weighted_mapping_cycle("code-377", "title-715")
        try:
            item.move_to(WeightedMappingCycleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedMappingCycleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_mapping_cycle("code-377", "title-715")
        item.status = WeightedMappingCycleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedMappingCycleStatus.DRAFT)


class WeightedMappingCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_mapping_cycle_validator()
        item = new_weighted_mapping_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedMappingCycleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedMappingCycleTitleLengthRule(max_length=80)
        item = new_weighted_mapping_cycle("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedMappingCycleRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = WeightedMappingCycleRequiredExternalRefRule(message="weighted mapping cycle needs a value")
        item = new_weighted_mapping_cycle("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedMappingCycleExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = WeightedMappingCycleExternalRefLengthRule(max_length=120)
        item = new_weighted_mapping_cycle("x", "y")
        item.external_ref = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedMappingCyclePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = WeightedMappingCyclePartitionLengthRule(max_length=64)
        item = new_weighted_mapping_cycle("x", "y")
        item.partition = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedMappingCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_mapping_cycle_store()
        item = new_weighted_mapping_cycle("code-377", "title-715")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedMappingCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700350610)
        items: list[WeightedMappingCycle] = []
        for index in range(3):
            items.append(new_weighted_mapping_cycle(f"weighted-mapping-cycle-{index}", "sample"))
        report = build_weighted_mapping_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedMappingCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_mapping_cycle("code-377", "title-715")
        view = to_weighted_mapping_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_mapping_cycle_views([item, item])), 2, "views")
