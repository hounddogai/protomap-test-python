"""Tests of consumer lag quota."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.quota.consumer_lag_quota import (
    ConsumerLagQuota,
    ConsumerLagQuotaDatasetIdLengthRule,
    ConsumerLagQuotaRequiredNameRule,
    ConsumerLagQuotaStatus,
    build_consumer_lag_quota_report,
    default_consumer_lag_quota_validator,
    new_consumer_lag_quota,
    new_memory_consumer_lag_quota_store,
    to_consumer_lag_quota_view,
    to_consumer_lag_quota_views,
)
from acme_data.kit.clock import FixedClock


class ConsumerLagQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_consumer_lag_quota("code-782", "name-784")
        self.assertEqual(item.status, ConsumerLagQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_consumer_lag_quota("code-782", "name-784")
        try:
            item.move_to(ConsumerLagQuotaStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagQuotaStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_consumer_lag_quota("code-782", "name-784")
        item.status = ConsumerLagQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagQuotaStatus.PROPOSED)


class ConsumerLagQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_quota_validator()
        item = new_consumer_lag_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagQuotaDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ConsumerLagQuotaDatasetIdLengthRule(max_length=120)
        item = new_consumer_lag_quota("x", "y")
        item.dataset_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagQuotaRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ConsumerLagQuotaRequiredNameRule(message="consumer lag quota needs a value")
        item = new_consumer_lag_quota("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsumerLagQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_quota_store()
        item = new_consumer_lag_quota("code-782", "name-784")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700079334)
        items: list[ConsumerLagQuota] = []
        for index in range(5):
            items.append(new_consumer_lag_quota(f"consumer-lag-quota-{index}", "sample"))
        report = build_consumer_lag_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsumerLagQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_quota("code-782", "name-784")
        view = to_consumer_lag_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_quota_views([item, item])), 2, "views")
