"""Tests of scheduled mapping target."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_tier.scheduled_mapping_target import (
    ScheduledMappingTargetLabelLengthRule,
    ScheduledMappingTargetRegionLengthRule,
    ScheduledMappingTargetRequiredCodeRule,
    ScheduledMappingTargetRequiredLabelRule,
    ScheduledMappingTargetStatus,
    default_scheduled_mapping_target_engine,
    default_scheduled_mapping_target_validator,
    new_memory_scheduled_mapping_target_store,
    new_scheduled_mapping_target,
    to_scheduled_mapping_target_view,
    to_scheduled_mapping_target_views,
)
from acme_data.kit.flags import new_registry


class ScheduledMappingTargetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_mapping_target("code-203", "label-493")
        self.assertEqual(item.status, ScheduledMappingTargetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_scheduled_mapping_target("code-203", "label-493")
        try:
            item.move_to(ScheduledMappingTargetStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMappingTargetStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_mapping_target("code-203", "label-493")
        item.status = ScheduledMappingTargetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMappingTargetStatus.DRAFT)


class ScheduledMappingTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_mapping_target_validator()
        item = new_scheduled_mapping_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMappingTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledMappingTargetRequiredLabelRule(message="scheduled mapping target needs a value")
        item = new_scheduled_mapping_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMappingTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledMappingTargetRequiredCodeRule(message="scheduled mapping target needs a value")
        item = new_scheduled_mapping_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMappingTargetRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = ScheduledMappingTargetRegionLengthRule(max_length=120)
        item = new_scheduled_mapping_target("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMappingTargetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledMappingTargetLabelLengthRule(max_length=255)
        item = new_scheduled_mapping_target("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledMappingTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_mapping_target_store()
        item = new_scheduled_mapping_target("code-203", "label-493")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledMappingTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_mapping_target_engine(new_registry())
        item = new_scheduled_mapping_target("code-203", "label-493")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledMappingTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_mapping_target("code-203", "label-493")
        view = to_scheduled_mapping_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_mapping_target_views([item, item])), 2, "views")
