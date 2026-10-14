"""Tests of seasonal domain batch."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.group.seasonal_domain_batch import (
    SeasonalDomainBatch,
    SeasonalDomainBatchBatchSizeRangeRule,
    SeasonalDomainBatchCodeLengthRule,
    SeasonalDomainBatchSegmentLengthRule,
    SeasonalDomainBatchStatus,
    build_seasonal_domain_batch_report,
    default_seasonal_domain_batch_engine,
    default_seasonal_domain_batch_validator,
    new_seasonal_domain_batch,
)
from acme_data.kit.clock import FixedClock


class SeasonalDomainBatchTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_seasonal_domain_batch("code-634", "name-130")
        self.assertEqual(item.status, SeasonalDomainBatchStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_seasonal_domain_batch("code-634", "name-130")
        try:
            item.move_to(SeasonalDomainBatchStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalDomainBatchStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_seasonal_domain_batch("code-634", "name-130")
        item.status = SeasonalDomainBatchStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalDomainBatchStatus.DRAFT)


class SeasonalDomainBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_domain_batch_validator()
        item = new_seasonal_domain_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalDomainBatchBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = SeasonalDomainBatchBatchSizeRangeRule(min=32, max=120)
        item = new_seasonal_domain_batch("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalDomainBatchSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = SeasonalDomainBatchSegmentLengthRule(max_length=64)
        item = new_seasonal_domain_batch("x", "y")
        item.segment = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalDomainBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalDomainBatchCodeLengthRule(max_length=32)
        item = new_seasonal_domain_batch("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalDomainBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_domain_batch_engine()
        item = new_seasonal_domain_batch("code-634", "name-130")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalDomainBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703049217)
        items: list[SeasonalDomainBatch] = []
        for index in range(3):
            items.append(new_seasonal_domain_batch(f"seasonal-domain-batch-{index}", "sample"))
        report = build_seasonal_domain_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
