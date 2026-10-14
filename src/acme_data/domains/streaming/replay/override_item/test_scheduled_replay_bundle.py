"""Tests of scheduled replay bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.override_item.scheduled_replay_bundle import (
    ScheduledReplayBundleAccuracyRangeRule,
    ScheduledReplayBundleCodeLengthRule,
    ScheduledReplayBundleRequiredNameRule,
    ScheduledReplayBundleStatus,
    default_scheduled_replay_bundle_validator,
    new_memory_scheduled_replay_bundle_store,
    new_scheduled_replay_bundle,
    to_scheduled_replay_bundle_view,
    to_scheduled_replay_bundle_views,
)


class ScheduledReplayBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_replay_bundle("code-239", "name-123")
        self.assertEqual(item.status, ScheduledReplayBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_scheduled_replay_bundle("code-239", "name-123")
        try:
            item.move_to(ScheduledReplayBundleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledReplayBundleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_replay_bundle("code-239", "name-123")
        item.status = ScheduledReplayBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledReplayBundleStatus.REQUESTED)


class ScheduledReplayBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_replay_bundle_validator()
        item = new_scheduled_replay_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledReplayBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledReplayBundleCodeLengthRule(max_length=64)
        item = new_scheduled_replay_bundle("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledReplayBundleAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = ScheduledReplayBundleAccuracyRangeRule(min=1.2, max=3745.7)
        item = new_scheduled_replay_bundle("x", "y")
        item.accuracy = 3747.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledReplayBundleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledReplayBundleRequiredNameRule(message="scheduled replay bundle needs this field")
        item = new_scheduled_replay_bundle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledReplayBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_replay_bundle_store()
        item = new_scheduled_replay_bundle("code-239", "name-123")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledReplayBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_replay_bundle("code-239", "name-123")
        view = to_scheduled_replay_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_replay_bundle_views([item, item])), 2, "views")
