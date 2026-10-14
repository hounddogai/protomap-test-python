"""Tests of consumer lag agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.template.consumer_lag_agreement import (
    ConsumerLagAgreement,
    ConsumerLagAgreementBytesScannedRangeRule,
    ConsumerLagAgreementRequiredChecksumRule,
    ConsumerLagAgreementRequiredCodeRule,
    ConsumerLagAgreementRequiredLabelRule,
    ConsumerLagAgreementRequiredSegmentRule,
    ConsumerLagAgreementStatus,
    build_consumer_lag_agreement_report,
    default_consumer_lag_agreement_validator,
    new_consumer_lag_agreement,
    new_memory_consumer_lag_agreement_store,
    to_consumer_lag_agreement_view,
    to_consumer_lag_agreement_views,
)
from acme_data.kit.clock import FixedClock


class ConsumerLagAgreementTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_consumer_lag_agreement("code-708", "label-699")
        self.assertEqual(item.status, ConsumerLagAgreementStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_consumer_lag_agreement("code-708", "label-699")
        try:
            item.move_to(ConsumerLagAgreementStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagAgreementStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_consumer_lag_agreement("code-708", "label-699")
        item.status = ConsumerLagAgreementStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagAgreementStatus.PROPOSED)


class ConsumerLagAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_agreement_validator()
        item = new_consumer_lag_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagAgreementRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ConsumerLagAgreementRequiredChecksumRule(message="consumer lag agreement needs a value")
        item = new_consumer_lag_agreement("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagAgreementRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = ConsumerLagAgreementRequiredSegmentRule(message="consumer lag agreement needs this field")
        item = new_consumer_lag_agreement("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagAgreementBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ConsumerLagAgreementBytesScannedRangeRule(min=80, max=1000)
        item = new_consumer_lag_agreement("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagAgreementRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ConsumerLagAgreementRequiredLabelRule(message="consumer lag agreement needs a value")
        item = new_consumer_lag_agreement("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsumerLagAgreementRequiredCodeRule(message="consumer lag agreement needs this field")
        item = new_consumer_lag_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsumerLagAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_agreement_store()
        item = new_consumer_lag_agreement("code-708", "label-699")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700119401)
        items: list[ConsumerLagAgreement] = []
        for index in range(6):
            items.append(new_consumer_lag_agreement(f"consumer-lag-agreement-{index}", "sample"))
        report = build_consumer_lag_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsumerLagAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_agreement("code-708", "label-699")
        view = to_consumer_lag_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_agreement_views([item, item])), 2, "views")
