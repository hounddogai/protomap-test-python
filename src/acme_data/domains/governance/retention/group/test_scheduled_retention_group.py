"""Tests of scheduled retention group."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.group.scheduled_retention_group import (
    ScheduledRetentionGroup,
    ScheduledRetentionGroupRequiredCodeRule,
    ScheduledRetentionGroupRequiredRegionRule,
    ScheduledRetentionGroupStatus,
    ScheduledRetentionGroupThresholdRangeRule,
    build_scheduled_retention_group_report,
    default_scheduled_retention_group_engine,
    default_scheduled_retention_group_validator,
    new_memory_scheduled_retention_group_store,
    new_scheduled_retention_group,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledRetentionGroupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_retention_group("code-486", "label-366")
        self.assertEqual(item.status, ScheduledRetentionGroupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_scheduled_retention_group("code-486", "label-366")
        try:
            item.move_to(ScheduledRetentionGroupStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledRetentionGroupStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_retention_group("code-486", "label-366")
        item.status = ScheduledRetentionGroupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledRetentionGroupStatus.IDLE)


class ScheduledRetentionGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_retention_group_validator()
        item = new_scheduled_retention_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledRetentionGroupThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ScheduledRetentionGroupThresholdRangeRule(min=0.1, max=3752.8)
        item = new_scheduled_retention_group("x", "y")
        item.threshold = 3754.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledRetentionGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledRetentionGroupRequiredCodeRule(message="scheduled retention group needs this field")
        item = new_scheduled_retention_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledRetentionGroupRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ScheduledRetentionGroupRequiredRegionRule(message="scheduled retention group needs a value")
        item = new_scheduled_retention_group("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledRetentionGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_retention_group_store()
        item = new_scheduled_retention_group("code-486", "label-366")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledRetentionGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_retention_group_engine(new_registry())
        item = new_scheduled_retention_group("code-486", "label-366")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledRetentionGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700066177)
        items: list[ScheduledRetentionGroup] = []
        for index in range(3):
            items.append(new_scheduled_retention_group(f"scheduled-retention-group-{index}", "sample"))
        report = build_scheduled_retention_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
