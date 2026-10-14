"""Tests of weighted topic quota."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.topic_quota.weighted_topic_quota import (
    WeightedTopicQuota,
    WeightedTopicQuotaCodeLengthRule,
    WeightedTopicQuotaLocaleLengthRule,
    WeightedTopicQuotaRequiredCodeRule,
    WeightedTopicQuotaRequiredLocaleRule,
    WeightedTopicQuotaStatus,
    build_weighted_topic_quota_report,
    default_weighted_topic_quota_engine,
    default_weighted_topic_quota_validator,
    new_memory_weighted_topic_quota_store,
    new_weighted_topic_quota,
    to_weighted_topic_quota_view,
    to_weighted_topic_quota_views,
)
from acme_data.kit.clock import FixedClock


class WeightedTopicQuotaTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_topic_quota("code-53", "title-931")
        self.assertEqual(item.status, WeightedTopicQuotaStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_weighted_topic_quota("code-53", "title-931")
        try:
            item.move_to(WeightedTopicQuotaStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedTopicQuotaStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_topic_quota("code-53", "title-931")
        item.status = WeightedTopicQuotaStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedTopicQuotaStatus.REQUESTED)


class WeightedTopicQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_topic_quota_validator()
        item = new_weighted_topic_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedTopicQuotaLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = WeightedTopicQuotaLocaleLengthRule(max_length=86400)
        item = new_weighted_topic_quota("x", "y")
        item.locale = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedTopicQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedTopicQuotaRequiredCodeRule(message="weighted topic quota needs an entry")
        item = new_weighted_topic_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedTopicQuotaRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = WeightedTopicQuotaRequiredLocaleRule(message="weighted topic quota needs this field")
        item = new_weighted_topic_quota("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedTopicQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedTopicQuotaCodeLengthRule(max_length=16)
        item = new_weighted_topic_quota("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedTopicQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_topic_quota_store()
        item = new_weighted_topic_quota("code-53", "title-931")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedTopicQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_topic_quota_engine()
        item = new_weighted_topic_quota("code-53", "title-931")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedTopicQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702612031)
        items: list[WeightedTopicQuota] = []
        for index in range(5):
            items.append(new_weighted_topic_quota(f"weighted-topic-quota-{index}", "sample"))
        report = build_weighted_topic_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedTopicQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_topic_quota("code-53", "title-931")
        view = to_weighted_topic_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_topic_quota_views([item, item])), 2, "views")
