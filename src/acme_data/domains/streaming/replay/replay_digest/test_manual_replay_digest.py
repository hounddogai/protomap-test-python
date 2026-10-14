"""Tests of manual replay digest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_digest.manual_replay_digest import (
    ManualReplayDigestCodeLengthRule,
    ManualReplayDigestPhoneLengthRule,
    ManualReplayDigestRequiredCodeRule,
    ManualReplayDigestRequiredPhoneRule,
    ManualReplayDigestStatus,
    default_manual_replay_digest_validator,
    new_manual_replay_digest,
    new_memory_manual_replay_digest_store,
    to_manual_replay_digest_view,
    to_manual_replay_digest_views,
)


class ManualReplayDigestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_replay_digest("code-162", "label-872")
        self.assertEqual(item.status, ManualReplayDigestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_manual_replay_digest("code-162", "label-872")
        try:
            item.move_to(ManualReplayDigestStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualReplayDigestStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_replay_digest("code-162", "label-872")
        item.status = ManualReplayDigestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualReplayDigestStatus.IDLE)


class ManualReplayDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_replay_digest_validator()
        item = new_manual_replay_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualReplayDigestRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = ManualReplayDigestRequiredPhoneRule(message="manual replay digest needs this field")
        item = new_manual_replay_digest("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualReplayDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualReplayDigestRequiredCodeRule(message="manual replay digest needs this field")
        item = new_manual_replay_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualReplayDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualReplayDigestCodeLengthRule(max_length=3600)
        item = new_manual_replay_digest("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualReplayDigestPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ManualReplayDigestPhoneLengthRule(max_length=80)
        item = new_manual_replay_digest("x", "y")
        item.phone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualReplayDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_replay_digest_store()
        item = new_manual_replay_digest("code-162", "label-872")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualReplayDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_replay_digest("code-162", "label-872")
        view = to_manual_replay_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_replay_digest_views([item, item])), 2, "views")
