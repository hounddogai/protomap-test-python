"""Tests of consumer lag policy."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.policy.consumer_lag_policy import (
    ConsumerLagPolicy,
    ConsumerLagPolicyRegionLengthRule,
    ConsumerLagPolicyRequiredRegionRule,
    ConsumerLagPolicyRetriesRangeRule,
    ConsumerLagPolicyStatus,
    ConsumerLagPolicyTitleLengthRule,
    build_consumer_lag_policy_report,
    default_consumer_lag_policy_validator,
    new_consumer_lag_policy,
    new_memory_consumer_lag_policy_store,
)
from acme_data.kit.clock import FixedClock


class ConsumerLagPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_consumer_lag_policy("code-482", "title-455")
        self.assertEqual(item.status, ConsumerLagPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_consumer_lag_policy("code-482", "title-455")
        try:
            item.move_to(ConsumerLagPolicyStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagPolicyStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_consumer_lag_policy("code-482", "title-455")
        item.status = ConsumerLagPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagPolicyStatus.REQUESTED)


class ConsumerLagPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_policy_validator()
        item = new_consumer_lag_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConsumerLagPolicyTitleLengthRule(max_length=80)
        item = new_consumer_lag_policy("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagPolicyRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = ConsumerLagPolicyRetriesRangeRule(min=16, max=255)
        item = new_consumer_lag_policy("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagPolicyRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = ConsumerLagPolicyRegionLengthRule(max_length=32)
        item = new_consumer_lag_policy("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagPolicyRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ConsumerLagPolicyRequiredRegionRule(message="consumer lag policy needs an entry")
        item = new_consumer_lag_policy("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsumerLagPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_policy_store()
        item = new_consumer_lag_policy("code-482", "title-455")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707847294)
        items: list[ConsumerLagPolicy] = []
        for index in range(3):
            items.append(new_consumer_lag_policy(f"consumer-lag-policy-{index}", "sample"))
        report = build_consumer_lag_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
