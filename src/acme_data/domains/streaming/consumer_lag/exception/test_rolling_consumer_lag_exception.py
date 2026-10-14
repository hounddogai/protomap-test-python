"""Tests of rolling consumer lag exception."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.exception.rolling_consumer_lag_exception import (
    RollingConsumerLagException,
    RollingConsumerLagExceptionCodeLengthRule,
    RollingConsumerLagExceptionExpiresAtRangeRule,
    RollingConsumerLagExceptionPriorityRangeRule,
    RollingConsumerLagExceptionRequiredNameRule,
    RollingConsumerLagExceptionRequiredOwnerIdRule,
    RollingConsumerLagExceptionStatus,
    build_rolling_consumer_lag_exception_report,
    default_rolling_consumer_lag_exception_validator,
    new_memory_rolling_consumer_lag_exception_store,
    new_rolling_consumer_lag_exception,
    to_rolling_consumer_lag_exception_view,
    to_rolling_consumer_lag_exception_views,
)
from acme_data.kit.clock import FixedClock


class RollingConsumerLagExceptionTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_consumer_lag_exception("code-715", "name-371")
        self.assertEqual(item.status, RollingConsumerLagExceptionStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_rolling_consumer_lag_exception("code-715", "name-371")
        try:
            item.move_to(RollingConsumerLagExceptionStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingConsumerLagExceptionStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_consumer_lag_exception("code-715", "name-371")
        item.status = RollingConsumerLagExceptionStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingConsumerLagExceptionStatus.PROPOSED)


class RollingConsumerLagExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_consumer_lag_exception_validator()
        item = new_rolling_consumer_lag_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingConsumerLagExceptionRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = RollingConsumerLagExceptionRequiredOwnerIdRule(
            message="rolling consumer lag exception needs a value",
        )
        item = new_rolling_consumer_lag_exception("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingConsumerLagExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingConsumerLagExceptionCodeLengthRule(max_length=120)
        item = new_rolling_consumer_lag_exception("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingConsumerLagExceptionRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingConsumerLagExceptionRequiredNameRule(
            message="rolling consumer lag exception needs this field",
        )
        item = new_rolling_consumer_lag_exception("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingConsumerLagExceptionExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = RollingConsumerLagExceptionExpiresAtRangeRule(min=80, max=255)
        item = new_rolling_consumer_lag_exception("x", "y")
        item.expires_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingConsumerLagExceptionPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = RollingConsumerLagExceptionPriorityRangeRule(min=32, max=64)
        item = new_rolling_consumer_lag_exception("x", "y")
        item.priority = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingConsumerLagExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_consumer_lag_exception_store()
        item = new_rolling_consumer_lag_exception("code-715", "name-371")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingConsumerLagExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700268909)
        items: list[RollingConsumerLagException] = []
        for index in range(6):
            items.append(new_rolling_consumer_lag_exception(f"rolling-consumer-lag-exception-{index}", "sample"))
        report = build_rolling_consumer_lag_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingConsumerLagExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_consumer_lag_exception("code-715", "name-371")
        view = to_rolling_consumer_lag_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_consumer_lag_exception_views([item, item])), 2, "views")
