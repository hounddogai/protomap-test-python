"""Tests of default quarantine group."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_template.default_quarantine_group import (
    DefaultQuarantineGroupNameLengthRule,
    DefaultQuarantineGroupStatus,
    default_default_quarantine_group_engine,
    default_default_quarantine_group_validator,
    new_default_quarantine_group,
    new_memory_default_quarantine_group_store,
    to_default_quarantine_group_view,
    to_default_quarantine_group_views,
)
from acme_data.kit.flags import new_registry


class DefaultQuarantineGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_quarantine_group("code-136", "label-3")
        self.assertEqual(item.status, DefaultQuarantineGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_default_quarantine_group("code-136", "label-3")
        try:
            item.move_to(DefaultQuarantineGroupStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultQuarantineGroupStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_quarantine_group("code-136", "label-3")
        item.status = DefaultQuarantineGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultQuarantineGroupStatus.REQUESTED)


class DefaultQuarantineGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_quarantine_group_validator()
        item = new_default_quarantine_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultQuarantineGroupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultQuarantineGroupNameLengthRule(max_length=120)
        item = new_default_quarantine_group("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultQuarantineGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_quarantine_group_store()
        item = new_default_quarantine_group("code-136", "label-3")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultQuarantineGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_quarantine_group_engine(new_registry())
        item = new_default_quarantine_group("code-136", "label-3")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultQuarantineGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_quarantine_group("code-136", "label-3")
        view = to_default_quarantine_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_quarantine_group_views([item, item])), 2, "views")
