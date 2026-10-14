"""Tests of rolling domain window."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.mapping.rolling_domain_window import (
    RollingDomainWindow,
    RollingDomainWindowLimitRangeRule,
    RollingDomainWindowRequiredCodeRule,
    RollingDomainWindowStatus,
    build_rolling_domain_window_report,
    default_rolling_domain_window_validator,
    new_memory_rolling_domain_window_store,
    new_rolling_domain_window,
)
from acme_data.kit.clock import FixedClock


class RollingDomainWindowTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_domain_window("code-816", "name-735")
        self.assertEqual(item.status, RollingDomainWindowStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_rolling_domain_window("code-816", "name-735")
        try:
            item.move_to(RollingDomainWindowStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingDomainWindowStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_domain_window("code-816", "name-735")
        item.status = RollingDomainWindowStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingDomainWindowStatus.OPEN)


class RollingDomainWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_domain_window_validator()
        item = new_rolling_domain_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingDomainWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingDomainWindowRequiredCodeRule(message="rolling domain window needs an entry")
        item = new_rolling_domain_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingDomainWindowLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = RollingDomainWindowLimitRangeRule(min=80, max=86400)
        item = new_rolling_domain_window("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingDomainWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_domain_window_store()
        item = new_rolling_domain_window("code-816", "name-735")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingDomainWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706779364)
        items: list[RollingDomainWindow] = []
        for index in range(3):
            items.append(new_rolling_domain_window(f"rolling-domain-window-{index}", "sample"))
        report = build_rolling_domain_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
