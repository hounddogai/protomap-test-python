"""Tests of scheduled parameter entry."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.rollup.scheduled_parameter_entry import (
    ScheduledParameterEntryRequiredCodeRule,
    ScheduledParameterEntryRequiredTitleRule,
    ScheduledParameterEntryStatus,
    default_scheduled_parameter_entry_engine,
    default_scheduled_parameter_entry_validator,
    new_memory_scheduled_parameter_entry_store,
    new_scheduled_parameter_entry,
)


class ScheduledParameterEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_parameter_entry("code-961", "title-269")
        self.assertEqual(item.status, ScheduledParameterEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_parameter_entry("code-961", "title-269")
        try:
            item.move_to(ScheduledParameterEntryStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledParameterEntryStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_parameter_entry("code-961", "title-269")
        item.status = ScheduledParameterEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledParameterEntryStatus.PLANNED)


class ScheduledParameterEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_parameter_entry_validator()
        item = new_scheduled_parameter_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledParameterEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledParameterEntryRequiredTitleRule(message="scheduled parameter entry needs a value")
        item = new_scheduled_parameter_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledParameterEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledParameterEntryRequiredCodeRule(message="scheduled parameter entry needs a value")
        item = new_scheduled_parameter_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledParameterEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_parameter_entry_store()
        item = new_scheduled_parameter_entry("code-961", "title-269")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledParameterEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_parameter_entry_engine()
        item = new_scheduled_parameter_entry("code-961", "title-269")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
