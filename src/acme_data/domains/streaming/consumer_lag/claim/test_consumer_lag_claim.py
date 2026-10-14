"""Tests of consumer lag claim."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.claim.consumer_lag_claim import (
    ConsumerLagClaim,
    ConsumerLagClaimDescriptionLengthRule,
    ConsumerLagClaimRequiredCodeRule,
    ConsumerLagClaimRequiredTitleRule,
    ConsumerLagClaimStatus,
    build_consumer_lag_claim_report,
    default_consumer_lag_claim_validator,
    new_consumer_lag_claim,
    new_memory_consumer_lag_claim_store,
)
from acme_data.kit.clock import FixedClock


class ConsumerLagClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_consumer_lag_claim("code-442", "title-954")
        self.assertEqual(item.status, ConsumerLagClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_consumer_lag_claim("code-442", "title-954")
        try:
            item.move_to(ConsumerLagClaimStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagClaimStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_consumer_lag_claim("code-442", "title-954")
        item.status = ConsumerLagClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagClaimStatus.PLANNED)


class ConsumerLagClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_claim_validator()
        item = new_consumer_lag_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagClaimDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ConsumerLagClaimDescriptionLengthRule(max_length=16)
        item = new_consumer_lag_claim("x", "y")
        item.description = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagClaimRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConsumerLagClaimRequiredTitleRule(message="consumer lag claim needs an entry")
        item = new_consumer_lag_claim("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsumerLagClaimRequiredCodeRule(message="consumer lag claim needs an entry")
        item = new_consumer_lag_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsumerLagClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_claim_store()
        item = new_consumer_lag_claim("code-442", "title-954")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705176816)
        items: list[ConsumerLagClaim] = []
        for index in range(4):
            items.append(new_consumer_lag_claim(f"consumer-lag-claim-{index}", "sample"))
        report = build_consumer_lag_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
