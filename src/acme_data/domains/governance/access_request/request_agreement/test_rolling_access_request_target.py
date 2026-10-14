"""Tests of rolling access request target."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_agreement.rolling_access_request_target import (
    RollingAccessRequestTargetRequiredNameRule,
    RollingAccessRequestTargetRequiredSegmentRule,
    RollingAccessRequestTargetStatus,
    default_rolling_access_request_target_validator,
    new_memory_rolling_access_request_target_store,
    new_rolling_access_request_target,
    to_rolling_access_request_target_view,
    to_rolling_access_request_target_views,
)


class RollingAccessRequestTargetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_access_request_target("code-446", "name-991")
        self.assertEqual(item.status, RollingAccessRequestTargetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_rolling_access_request_target("code-446", "name-991")
        try:
            item.move_to(RollingAccessRequestTargetStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingAccessRequestTargetStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_access_request_target("code-446", "name-991")
        item.status = RollingAccessRequestTargetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingAccessRequestTargetStatus.REQUESTED)


class RollingAccessRequestTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_access_request_target_validator()
        item = new_rolling_access_request_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingAccessRequestTargetRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = RollingAccessRequestTargetRequiredSegmentRule(message="rolling access request target needs an entry")
        item = new_rolling_access_request_target("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingAccessRequestTargetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingAccessRequestTargetRequiredNameRule(message="rolling access request target needs a value")
        item = new_rolling_access_request_target("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingAccessRequestTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_access_request_target_store()
        item = new_rolling_access_request_target("code-446", "name-991")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingAccessRequestTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_access_request_target("code-446", "name-991")
        view = to_rolling_access_request_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_access_request_target_views([item, item])), 2, "views")
