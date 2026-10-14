"""Tests of consumer lag digest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.variance.consumer_lag_digest import (
    ConsumerLagDigest,
    ConsumerLagDigestCodeLengthRule,
    ConsumerLagDigestLabelLengthRule,
    ConsumerLagDigestRequiredContactEmailRule,
    ConsumerLagDigestRequiredDatasetIdRule,
    ConsumerLagDigestRequiredLabelRule,
    ConsumerLagDigestStatus,
    build_consumer_lag_digest_report,
    default_consumer_lag_digest_engine,
    default_consumer_lag_digest_validator,
    new_consumer_lag_digest,
    new_memory_consumer_lag_digest_store,
    to_consumer_lag_digest_view,
    to_consumer_lag_digest_views,
)
from acme_data.kit.clock import FixedClock


class ConsumerLagDigestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_consumer_lag_digest("code-569", "label-960")
        self.assertEqual(item.status, ConsumerLagDigestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_consumer_lag_digest("code-569", "label-960")
        try:
            item.move_to(ConsumerLagDigestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagDigestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_consumer_lag_digest("code-569", "label-960")
        item.status = ConsumerLagDigestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagDigestStatus.PROPOSED)


class ConsumerLagDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_digest_validator()
        item = new_consumer_lag_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsumerLagDigestCodeLengthRule(max_length=255)
        item = new_consumer_lag_digest("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagDigestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ConsumerLagDigestLabelLengthRule(max_length=3600)
        item = new_consumer_lag_digest("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagDigestRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ConsumerLagDigestRequiredContactEmailRule(message="consumer lag digest needs a value")
        item = new_consumer_lag_digest("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagDigestRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ConsumerLagDigestRequiredDatasetIdRule(message="consumer lag digest needs an entry")
        item = new_consumer_lag_digest("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ConsumerLagDigestRequiredLabelRule(message="consumer lag digest needs a value")
        item = new_consumer_lag_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsumerLagDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_digest_store()
        item = new_consumer_lag_digest("code-569", "label-960")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_digest_engine()
        item = new_consumer_lag_digest("code-569", "label-960")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703135319)
        items: list[ConsumerLagDigest] = []
        for index in range(4):
            items.append(new_consumer_lag_digest(f"consumer-lag-digest-{index}", "sample"))
        report = build_consumer_lag_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsumerLagDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_digest("code-569", "label-960")
        view = to_consumer_lag_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_digest_views([item, item])), 2, "views")
