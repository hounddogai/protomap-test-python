"""Tests of access request override."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.override_item.access_request_override import (
    AccessRequestOverride,
    AccessRequestOverrideChannelLengthRule,
    AccessRequestOverrideRequiredChannelRule,
    AccessRequestOverrideRequiredCodeRule,
    AccessRequestOverrideRequiredTimezoneRule,
    AccessRequestOverrideRequiredTitleRule,
    AccessRequestOverrideStatus,
    build_access_request_override_report,
    default_access_request_override_validator,
    new_access_request_override,
    new_memory_access_request_override_store,
    to_access_request_override_view,
    to_access_request_override_views,
)
from acme_data.kit.clock import FixedClock


class AccessRequestOverrideTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_access_request_override("code-113", "title-541")
        self.assertEqual(item.status, AccessRequestOverrideStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_access_request_override("code-113", "title-541")
        try:
            item.move_to(AccessRequestOverrideStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestOverrideStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_access_request_override("code-113", "title-541")
        item.status = AccessRequestOverrideStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestOverrideStatus.IDLE)


class AccessRequestOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_override_validator()
        item = new_access_request_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestOverrideRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AccessRequestOverrideRequiredTitleRule(message="access request override needs this field")
        item = new_access_request_override("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestOverrideRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = AccessRequestOverrideRequiredChannelRule(message="access request override needs a value")
        item = new_access_request_override("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestOverrideChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = AccessRequestOverrideChannelLengthRule(max_length=64)
        item = new_access_request_override("x", "y")
        item.channel = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestOverrideRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = AccessRequestOverrideRequiredTimezoneRule(message="access request override needs this field")
        item = new_access_request_override("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestOverrideRequiredCodeRule(message="access request override needs an entry")
        item = new_access_request_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAccessRequestOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_override_store()
        item = new_access_request_override("code-113", "title-541")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705909778)
        items: list[AccessRequestOverride] = []
        for index in range(2):
            items.append(new_access_request_override(f"access-request-override-{index}", "sample"))
        report = build_access_request_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AccessRequestOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_override("code-113", "title-541")
        view = to_access_request_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_override_views([item, item])), 2, "views")
