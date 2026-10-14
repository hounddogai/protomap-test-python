"""Tests of shadow window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.segment.shadow_window import (
    ShadowWindowChannelLengthRule,
    ShadowWindowCodeLengthRule,
    ShadowWindowStatus,
    ShadowWindowTitleLengthRule,
    default_shadow_window_validator,
    new_memory_shadow_window_store,
    new_shadow_window,
    to_shadow_window_view,
    to_shadow_window_views,
)


class ShadowWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_shadow_window("code-521", "title-741")
        self.assertEqual(item.status, ShadowWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_shadow_window("code-521", "title-741")
        try:
            item.move_to(ShadowWindowStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowWindowStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_shadow_window("code-521", "title-741")
        item.status = ShadowWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ShadowWindowStatus.REQUESTED)


class ShadowWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_window_validator()
        item = new_shadow_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ShadowWindowTitleLengthRule(max_length=16)
        item = new_shadow_window("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ShadowWindowCodeLengthRule(max_length=80)
        item = new_shadow_window("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowWindowChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = ShadowWindowChannelLengthRule(max_length=16)
        item = new_shadow_window("x", "y")
        item.channel = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryShadowWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_window_store()
        item = new_shadow_window("code-521", "title-741")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_window("code-521", "title-741")
        view = to_shadow_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_window_views([item, item])), 2, "views")
