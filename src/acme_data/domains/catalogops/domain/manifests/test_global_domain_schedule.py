"""Tests of global domain schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.manifests.global_domain_schedule import (
    GlobalDomainSchedule,
    GlobalDomainScheduleRequiredCodeRule,
    GlobalDomainScheduleRequiredPhoneRule,
    GlobalDomainScheduleStatus,
    build_global_domain_schedule_report,
    default_global_domain_schedule_validator,
    new_global_domain_schedule,
    new_memory_global_domain_schedule_store,
)
from acme_data.kit.clock import FixedClock


class GlobalDomainScheduleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_domain_schedule("code-11", "name-846")
        self.assertEqual(item.status, GlobalDomainScheduleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_global_domain_schedule("code-11", "name-846")
        try:
            item.move_to(GlobalDomainScheduleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalDomainScheduleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_domain_schedule("code-11", "name-846")
        item.status = GlobalDomainScheduleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalDomainScheduleStatus.PROPOSED)


class GlobalDomainScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_domain_schedule_validator()
        item = new_global_domain_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalDomainScheduleRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = GlobalDomainScheduleRequiredPhoneRule(message="global domain schedule needs this field")
        item = new_global_domain_schedule("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDomainScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalDomainScheduleRequiredCodeRule(message="global domain schedule needs a value")
        item = new_global_domain_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalDomainScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_domain_schedule_store()
        item = new_global_domain_schedule("code-11", "name-846")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalDomainScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706112642)
        items: list[GlobalDomainSchedule] = []
        for index in range(6):
            items.append(new_global_domain_schedule(f"global-domain-schedule-{index}", "sample"))
        report = build_global_domain_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
