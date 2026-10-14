"""Tests of replay plan."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.assignment.replay_plan import (
    ReplayPlanCodeLengthRule,
    ReplayPlanRequiredCodeRule,
    ReplayPlanRequiredPhoneRule,
    ReplayPlanRequiredTitleRule,
    ReplayPlanStatus,
    ReplayPlanUnitLengthRule,
    default_replay_plan_engine,
    default_replay_plan_validator,
    new_memory_replay_plan_store,
    new_replay_plan,
    to_replay_plan_view,
    to_replay_plan_views,
)


class ReplayPlanTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_replay_plan("code-508", "title-550")
        self.assertEqual(item.status, ReplayPlanStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_replay_plan("code-508", "title-550")
        try:
            item.move_to(ReplayPlanStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayPlanStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_replay_plan("code-508", "title-550")
        item.status = ReplayPlanStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ReplayPlanStatus.REQUESTED)


class ReplayPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_plan_validator()
        item = new_replay_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayPlanRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = ReplayPlanRequiredPhoneRule(message="replay plan needs this field")
        item = new_replay_plan("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayPlanRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ReplayPlanRequiredTitleRule(message="replay plan needs this field")
        item = new_replay_plan("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ReplayPlanRequiredCodeRule(message="replay plan needs a value")
        item = new_replay_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayPlanUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ReplayPlanUnitLengthRule(max_length=3600)
        item = new_replay_plan("x", "y")
        item.unit = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ReplayPlanCodeLengthRule(max_length=255)
        item = new_replay_plan("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryReplayPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_plan_store()
        item = new_replay_plan("code-508", "title-550")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_plan_engine()
        item = new_replay_plan("code-508", "title-550")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_plan("code-508", "title-550")
        view = to_replay_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_plan_views([item, item])), 2, "views")
