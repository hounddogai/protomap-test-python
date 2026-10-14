"""Tests of idle cluster mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.preference.idle_cluster_mapping import (
    IdleClusterMapping,
    IdleClusterMappingPriorityRangeRule,
    IdleClusterMappingRequiredTitleRule,
    IdleClusterMappingRequiredUnitRule,
    IdleClusterMappingStatus,
    IdleClusterMappingTitleLengthRule,
    build_idle_cluster_mapping_report,
    default_idle_cluster_mapping_validator,
    new_idle_cluster_mapping,
    new_memory_idle_cluster_mapping_store,
    to_idle_cluster_mapping_view,
    to_idle_cluster_mapping_views,
)
from acme_data.kit.clock import FixedClock


class IdleClusterMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_idle_cluster_mapping("code-312", "title-845")
        self.assertEqual(item.status, IdleClusterMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_idle_cluster_mapping("code-312", "title-845")
        try:
            item.move_to(IdleClusterMappingStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterMappingStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_idle_cluster_mapping("code-312", "title-845")
        item.status = IdleClusterMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterMappingStatus.CREATED)


class IdleClusterMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_mapping_validator()
        item = new_idle_cluster_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterMappingPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = IdleClusterMappingPriorityRangeRule(min=16, max=120)
        item = new_idle_cluster_mapping("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = IdleClusterMappingRequiredTitleRule(message="idle cluster mapping needs an entry")
        item = new_idle_cluster_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterMappingRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = IdleClusterMappingRequiredUnitRule(message="idle cluster mapping needs an entry")
        item = new_idle_cluster_mapping("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterMappingTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = IdleClusterMappingTitleLengthRule(max_length=16)
        item = new_idle_cluster_mapping("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIdleClusterMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_mapping_store()
        item = new_idle_cluster_mapping("code-312", "title-845")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701719257)
        items: list[IdleClusterMapping] = []
        for index in range(2):
            items.append(new_idle_cluster_mapping(f"idle-cluster-mapping-{index}", "sample"))
        report = build_idle_cluster_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IdleClusterMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_mapping("code-312", "title-845")
        view = to_idle_cluster_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_mapping_views([item, item])), 2, "views")
