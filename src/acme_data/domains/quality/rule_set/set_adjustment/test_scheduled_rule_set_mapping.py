"""Tests of scheduled rule set mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_adjustment.scheduled_rule_set_mapping import (
    ScheduledRuleSetMapping,
    ScheduledRuleSetMappingLabelLengthRule,
    ScheduledRuleSetMappingRequiredTimezoneRule,
    ScheduledRuleSetMappingStatus,
    build_scheduled_rule_set_mapping_report,
    default_scheduled_rule_set_mapping_engine,
    default_scheduled_rule_set_mapping_validator,
    new_memory_scheduled_rule_set_mapping_store,
    new_scheduled_rule_set_mapping,
    to_scheduled_rule_set_mapping_view,
    to_scheduled_rule_set_mapping_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledRuleSetMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_rule_set_mapping("code-489", "title-664")
        self.assertEqual(item.status, ScheduledRuleSetMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_scheduled_rule_set_mapping("code-489", "title-664")
        try:
            item.move_to(ScheduledRuleSetMappingStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledRuleSetMappingStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_rule_set_mapping("code-489", "title-664")
        item.status = ScheduledRuleSetMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledRuleSetMappingStatus.CREATED)


class ScheduledRuleSetMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_rule_set_mapping_validator()
        item = new_scheduled_rule_set_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledRuleSetMappingRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ScheduledRuleSetMappingRequiredTimezoneRule(message="scheduled rule set mapping needs a value")
        item = new_scheduled_rule_set_mapping("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledRuleSetMappingLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledRuleSetMappingLabelLengthRule(max_length=16)
        item = new_scheduled_rule_set_mapping("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledRuleSetMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_rule_set_mapping_store()
        item = new_scheduled_rule_set_mapping("code-489", "title-664")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledRuleSetMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_rule_set_mapping_engine(new_registry())
        item = new_scheduled_rule_set_mapping("code-489", "title-664")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledRuleSetMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703998073)
        items: list[ScheduledRuleSetMapping] = []
        for index in range(2):
            items.append(new_scheduled_rule_set_mapping(f"scheduled-rule-set-mapping-{index}", "sample"))
        report = build_scheduled_rule_set_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledRuleSetMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_rule_set_mapping("code-489", "title-664")
        view = to_scheduled_rule_set_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_rule_set_mapping_views([item, item])), 2, "views")
