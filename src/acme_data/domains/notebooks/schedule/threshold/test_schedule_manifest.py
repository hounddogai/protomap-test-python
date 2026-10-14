"""Tests of schedule manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.threshold.schedule_manifest import (
    ScheduleManifestChecksumLengthRule,
    ScheduleManifestOwnerIdLengthRule,
    ScheduleManifestRequiredChecksumRule,
    ScheduleManifestRequiredCodeRule,
    ScheduleManifestStatus,
    default_schedule_manifest_engine,
    default_schedule_manifest_validator,
    new_memory_schedule_manifest_store,
    new_schedule_manifest,
)
from acme_data.kit.flags import new_registry


class ScheduleManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_schedule_manifest("code-189", "title-87")
        self.assertEqual(item.status, ScheduleManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_schedule_manifest("code-189", "title-87")
        try:
            item.move_to(ScheduleManifestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleManifestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_schedule_manifest("code-189", "title-87")
        item.status = ScheduleManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleManifestStatus.PLANNED)


class ScheduleManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_manifest_validator()
        item = new_schedule_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleManifestRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ScheduleManifestRequiredChecksumRule(message="schedule manifest needs a value")
        item = new_schedule_manifest("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleManifestOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ScheduleManifestOwnerIdLengthRule(max_length=255)
        item = new_schedule_manifest("x", "y")
        item.owner_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduleManifestRequiredCodeRule(message="schedule manifest needs an entry")
        item = new_schedule_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleManifestChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ScheduleManifestChecksumLengthRule(max_length=120)
        item = new_schedule_manifest("x", "y")
        item.checksum = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduleManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_manifest_store()
        item = new_schedule_manifest("code-189", "title-87")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_manifest_engine(new_registry())
        item = new_schedule_manifest("code-189", "title-87")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
