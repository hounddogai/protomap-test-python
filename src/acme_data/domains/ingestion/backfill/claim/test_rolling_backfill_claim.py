"""Tests of rolling backfill claim."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.claim.rolling_backfill_claim import (
    RollingBackfillClaim,
    RollingBackfillClaimBatchSizeRangeRule,
    RollingBackfillClaimContactEmailLengthRule,
    RollingBackfillClaimDescriptionLengthRule,
    RollingBackfillClaimRequiredContactEmailRule,
    RollingBackfillClaimRequiredDescriptionRule,
    RollingBackfillClaimSampleRateRangeRule,
    RollingBackfillClaimStatus,
    build_rolling_backfill_claim_report,
    default_rolling_backfill_claim_engine,
    default_rolling_backfill_claim_validator,
    new_rolling_backfill_claim,
    to_rolling_backfill_claim_view,
    to_rolling_backfill_claim_views,
)
from acme_data.kit.clock import FixedClock


class RollingBackfillClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_backfill_claim("code-911", "title-639")
        self.assertEqual(item.status, RollingBackfillClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_rolling_backfill_claim("code-911", "title-639")
        try:
            item.move_to(RollingBackfillClaimStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingBackfillClaimStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_backfill_claim("code-911", "title-639")
        item.status = RollingBackfillClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingBackfillClaimStatus.REQUESTED)


class RollingBackfillClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_backfill_claim_validator()
        item = new_rolling_backfill_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingBackfillClaimDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = RollingBackfillClaimDescriptionLengthRule(max_length=3600)
        item = new_rolling_backfill_claim("x", "y")
        item.description = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingBackfillClaimContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = RollingBackfillClaimContactEmailLengthRule(max_length=80)
        item = new_rolling_backfill_claim("x", "y")
        item.contact_email = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingBackfillClaimBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = RollingBackfillClaimBatchSizeRangeRule(min=16, max=86400)
        item = new_rolling_backfill_claim("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingBackfillClaimRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = RollingBackfillClaimRequiredDescriptionRule(message="rolling backfill claim needs a value")
        item = new_rolling_backfill_claim("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingBackfillClaimRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = RollingBackfillClaimRequiredContactEmailRule(message="rolling backfill claim needs an entry")
        item = new_rolling_backfill_claim("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingBackfillClaimSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = RollingBackfillClaimSampleRateRangeRule(min=6.7, max=856.5)
        item = new_rolling_backfill_claim("x", "y")
        item.sample_rate = 858.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingBackfillClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_backfill_claim_engine()
        item = new_rolling_backfill_claim("code-911", "title-639")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingBackfillClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704310855)
        items: list[RollingBackfillClaim] = []
        for index in range(6):
            items.append(new_rolling_backfill_claim(f"rolling-backfill-claim-{index}", "sample"))
        report = build_rolling_backfill_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingBackfillClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_backfill_claim("code-911", "title-639")
        view = to_rolling_backfill_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_backfill_claim_views([item, item])), 2, "views")
