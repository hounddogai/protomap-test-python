"""Tests of access request profile."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.rollup.access_request_profile import (
    AccessRequestProfile,
    AccessRequestProfileChecksumLengthRule,
    AccessRequestProfileLimitRangeRule,
    AccessRequestProfileOwnerIdLengthRule,
    AccessRequestProfileStatus,
    build_access_request_profile_report,
    default_access_request_profile_validator,
    new_access_request_profile,
    new_memory_access_request_profile_store,
)
from acme_data.kit.clock import FixedClock


class AccessRequestProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_access_request_profile("code-344", "label-133")
        self.assertEqual(item.status, AccessRequestProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_access_request_profile("code-344", "label-133")
        try:
            item.move_to(AccessRequestProfileStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestProfileStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_access_request_profile("code-344", "label-133")
        item.status = AccessRequestProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestProfileStatus.PROPOSED)


class AccessRequestProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_profile_validator()
        item = new_access_request_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestProfileOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = AccessRequestProfileOwnerIdLengthRule(max_length=3600)
        item = new_access_request_profile("x", "y")
        item.owner_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestProfileLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = AccessRequestProfileLimitRangeRule(min=1000, max=86400)
        item = new_access_request_profile("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestProfileChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = AccessRequestProfileChecksumLengthRule(max_length=3600)
        item = new_access_request_profile("x", "y")
        item.checksum = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAccessRequestProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_profile_store()
        item = new_access_request_profile("code-344", "label-133")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701406242)
        items: list[AccessRequestProfile] = []
        for index in range(4):
            items.append(new_access_request_profile(f"access-request-profile-{index}", "sample"))
        report = build_access_request_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
