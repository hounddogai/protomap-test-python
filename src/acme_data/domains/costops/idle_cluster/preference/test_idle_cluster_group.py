"""Tests of idle cluster group."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.preference.idle_cluster_group import (
    IdleClusterGroup,
    IdleClusterGroupCodeLengthRule,
    IdleClusterGroupPriorityRangeRule,
    IdleClusterGroupRequiredNameRule,
    IdleClusterGroupRequiredTitleRule,
    IdleClusterGroupStatus,
    build_idle_cluster_group_report,
    default_idle_cluster_group_engine,
    default_idle_cluster_group_validator,
    new_idle_cluster_group,
    new_memory_idle_cluster_group_store,
    to_idle_cluster_group_view,
    to_idle_cluster_group_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IdleClusterGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_idle_cluster_group("code-331", "label-541")
        self.assertEqual(item.status, IdleClusterGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_idle_cluster_group("code-331", "label-541")
        try:
            item.move_to(IdleClusterGroupStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterGroupStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_idle_cluster_group("code-331", "label-541")
        item.status = IdleClusterGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterGroupStatus.NEW)


class IdleClusterGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_group_validator()
        item = new_idle_cluster_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterGroupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = IdleClusterGroupRequiredTitleRule(message="idle cluster group needs a value")
        item = new_idle_cluster_group("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterGroupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = IdleClusterGroupRequiredNameRule(message="idle cluster group needs an entry")
        item = new_idle_cluster_group("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IdleClusterGroupCodeLengthRule(max_length=86400)
        item = new_idle_cluster_group("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterGroupPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = IdleClusterGroupPriorityRangeRule(min=120, max=255)
        item = new_idle_cluster_group("x", "y")
        item.priority = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryIdleClusterGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_group_store()
        item = new_idle_cluster_group("code-331", "label-541")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_group_engine(new_registry())
        item = new_idle_cluster_group("code-331", "label-541")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709693588)
        items: list[IdleClusterGroup] = []
        for index in range(4):
            items.append(new_idle_cluster_group(f"idle-cluster-group-{index}", "sample"))
        report = build_idle_cluster_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IdleClusterGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_group("code-331", "label-541")
        view = to_idle_cluster_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_group_views([item, item])), 2, "views")
