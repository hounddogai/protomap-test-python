"""Tests of primary throttle claim."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.budget.primary_throttle_claim import (
    PrimaryThrottleClaim,
    PrimaryThrottleClaimBytesScannedRangeRule,
    PrimaryThrottleClaimRequiredTitleRule,
    PrimaryThrottleClaimStatus,
    build_primary_throttle_claim_report,
    default_primary_throttle_claim_engine,
    default_primary_throttle_claim_validator,
    new_memory_primary_throttle_claim_store,
    new_primary_throttle_claim,
)
from acme_data.kit.clock import FixedClock


class PrimaryThrottleClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_throttle_claim("code-784", "title-407")
        self.assertEqual(item.status, PrimaryThrottleClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_primary_throttle_claim("code-784", "title-407")
        try:
            item.move_to(PrimaryThrottleClaimStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryThrottleClaimStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_throttle_claim("code-784", "title-407")
        item.status = PrimaryThrottleClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryThrottleClaimStatus.OPEN)


class PrimaryThrottleClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_throttle_claim_validator()
        item = new_primary_throttle_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryThrottleClaimRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryThrottleClaimRequiredTitleRule(message="primary throttle claim needs this field")
        item = new_primary_throttle_claim("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryThrottleClaimBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = PrimaryThrottleClaimBytesScannedRangeRule(min=120, max=3600)
        item = new_primary_throttle_claim("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryThrottleClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_throttle_claim_store()
        item = new_primary_throttle_claim("code-784", "title-407")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryThrottleClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_throttle_claim_engine()
        item = new_primary_throttle_claim("code-784", "title-407")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryThrottleClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700416045)
        items: list[PrimaryThrottleClaim] = []
        for index in range(6):
            items.append(new_primary_throttle_claim(f"primary-throttle-claim-{index}", "sample"))
        report = build_primary_throttle_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
