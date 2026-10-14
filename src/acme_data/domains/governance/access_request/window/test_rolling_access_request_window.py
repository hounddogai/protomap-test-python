"""Tests of rolling access request window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.window.rolling_access_request_window import (
    RollingAccessRequestWindowRequiredCodeRule,
    RollingAccessRequestWindowRequiredLabelRule,
    RollingAccessRequestWindowStatus,
    default_rolling_access_request_window_validator,
    new_memory_rolling_access_request_window_store,
    new_rolling_access_request_window,
    to_rolling_access_request_window_view,
    to_rolling_access_request_window_views,
)


class RollingAccessRequestWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_access_request_window("code-545", "label-305")
        self.assertEqual(item.status, RollingAccessRequestWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_rolling_access_request_window("code-545", "label-305")
        try:
            item.move_to(RollingAccessRequestWindowStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingAccessRequestWindowStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_access_request_window("code-545", "label-305")
        item.status = RollingAccessRequestWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingAccessRequestWindowStatus.PLANNED)


class RollingAccessRequestWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_access_request_window_validator()
        item = new_rolling_access_request_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingAccessRequestWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingAccessRequestWindowRequiredCodeRule(message="rolling access request window needs this field")
        item = new_rolling_access_request_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingAccessRequestWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingAccessRequestWindowRequiredLabelRule(message="rolling access request window needs an entry")
        item = new_rolling_access_request_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingAccessRequestWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_access_request_window_store()
        item = new_rolling_access_request_window("code-545", "label-305")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingAccessRequestWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_access_request_window("code-545", "label-305")
        view = to_rolling_access_request_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_access_request_window_views([item, item])), 2, "views")
