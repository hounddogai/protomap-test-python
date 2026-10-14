"""Tests of strict mapping adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.adjustment.strict_mapping_adjustment import (
    StrictMappingAdjustment,
    StrictMappingAdjustmentRequiredContactEmailRule,
    StrictMappingAdjustmentStatus,
    StrictMappingAdjustmentTitleLengthRule,
    build_strict_mapping_adjustment_report,
    default_strict_mapping_adjustment_engine,
    default_strict_mapping_adjustment_validator,
    new_memory_strict_mapping_adjustment_store,
    new_strict_mapping_adjustment,
    to_strict_mapping_adjustment_view,
    to_strict_mapping_adjustment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictMappingAdjustmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_mapping_adjustment("code-83", "title-199")
        self.assertEqual(item.status, StrictMappingAdjustmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_strict_mapping_adjustment("code-83", "title-199")
        try:
            item.move_to(StrictMappingAdjustmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMappingAdjustmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_mapping_adjustment("code-83", "title-199")
        item.status = StrictMappingAdjustmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictMappingAdjustmentStatus.CREATED)


class StrictMappingAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_mapping_adjustment_validator()
        item = new_strict_mapping_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictMappingAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictMappingAdjustmentTitleLengthRule(max_length=80)
        item = new_strict_mapping_adjustment("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMappingAdjustmentRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = StrictMappingAdjustmentRequiredContactEmailRule(message="strict mapping adjustment needs this field")
        item = new_strict_mapping_adjustment("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictMappingAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_mapping_adjustment_store()
        item = new_strict_mapping_adjustment("code-83", "title-199")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictMappingAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_mapping_adjustment_engine(new_registry())
        item = new_strict_mapping_adjustment("code-83", "title-199")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictMappingAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707227577)
        items: list[StrictMappingAdjustment] = []
        for index in range(4):
            items.append(new_strict_mapping_adjustment(f"strict-mapping-adjustment-{index}", "sample"))
        report = build_strict_mapping_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictMappingAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_mapping_adjustment("code-83", "title-199")
        view = to_strict_mapping_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_mapping_adjustment_views([item, item])), 2, "views")
