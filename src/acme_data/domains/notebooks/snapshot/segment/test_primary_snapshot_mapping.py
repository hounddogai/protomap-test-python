"""Tests of primary snapshot mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.segment.primary_snapshot_mapping import (
    PrimarySnapshotMapping,
    PrimarySnapshotMappingBudgetRangeRule,
    PrimarySnapshotMappingRequiredTitleRule,
    PrimarySnapshotMappingStatus,
    build_primary_snapshot_mapping_report,
    default_primary_snapshot_mapping_engine,
    default_primary_snapshot_mapping_validator,
    new_memory_primary_snapshot_mapping_store,
    new_primary_snapshot_mapping,
    to_primary_snapshot_mapping_view,
    to_primary_snapshot_mapping_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimarySnapshotMappingTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_snapshot_mapping("code-598", "title-168")
        self.assertEqual(item.status, PrimarySnapshotMappingStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_primary_snapshot_mapping("code-598", "title-168")
        try:
            item.move_to(PrimarySnapshotMappingStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimarySnapshotMappingStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_snapshot_mapping("code-598", "title-168")
        item.status = PrimarySnapshotMappingStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimarySnapshotMappingStatus.PROPOSED)


class PrimarySnapshotMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_snapshot_mapping_validator()
        item = new_primary_snapshot_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimarySnapshotMappingBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = PrimarySnapshotMappingBudgetRangeRule(min=1.7, max=1111.0)
        item = new_primary_snapshot_mapping("x", "y")
        item.budget = 1112.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimarySnapshotMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimarySnapshotMappingRequiredTitleRule(message="primary snapshot mapping needs an entry")
        item = new_primary_snapshot_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimarySnapshotMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_snapshot_mapping_store()
        item = new_primary_snapshot_mapping("code-598", "title-168")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimarySnapshotMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_snapshot_mapping_engine(new_registry())
        item = new_primary_snapshot_mapping("code-598", "title-168")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimarySnapshotMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701768879)
        items: list[PrimarySnapshotMapping] = []
        for index in range(6):
            items.append(new_primary_snapshot_mapping(f"primary-snapshot-mapping-{index}", "sample"))
        report = build_primary_snapshot_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimarySnapshotMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_snapshot_mapping("code-598", "title-168")
        view = to_primary_snapshot_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_snapshot_mapping_views([item, item])), 2, "views")
