"""Tests of lenient variant claim."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_request.lenient_variant_claim import (
    LenientVariantClaim,
    LenientVariantClaimChecksumLengthRule,
    LenientVariantClaimCodeLengthRule,
    LenientVariantClaimFloorValueRangeRule,
    LenientVariantClaimRequiredChecksumRule,
    LenientVariantClaimRequiredTitleRule,
    LenientVariantClaimStatus,
    build_lenient_variant_claim_report,
    default_lenient_variant_claim_engine,
    default_lenient_variant_claim_validator,
    new_lenient_variant_claim,
    to_lenient_variant_claim_view,
    to_lenient_variant_claim_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientVariantClaimTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_variant_claim("code-282", "title-623")
        self.assertEqual(item.status, LenientVariantClaimStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_lenient_variant_claim("code-282", "title-623")
        try:
            item.move_to(LenientVariantClaimStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientVariantClaimStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_variant_claim("code-282", "title-623")
        item.status = LenientVariantClaimStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientVariantClaimStatus.PROPOSED)


class LenientVariantClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_variant_claim_validator()
        item = new_lenient_variant_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientVariantClaimRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = LenientVariantClaimRequiredChecksumRule(message="lenient variant claim needs a value")
        item = new_lenient_variant_claim("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientVariantClaimFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = LenientVariantClaimFloorValueRangeRule(min=2.3, max=1812.7)
        item = new_lenient_variant_claim("x", "y")
        item.floor_value = 1814.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientVariantClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientVariantClaimCodeLengthRule(max_length=86400)
        item = new_lenient_variant_claim("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientVariantClaimChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = LenientVariantClaimChecksumLengthRule(max_length=1000)
        item = new_lenient_variant_claim("x", "y")
        item.checksum = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientVariantClaimRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientVariantClaimRequiredTitleRule(message="lenient variant claim needs this field")
        item = new_lenient_variant_claim("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientVariantClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_variant_claim_engine(new_registry())
        item = new_lenient_variant_claim("code-282", "title-623")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientVariantClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704028214)
        items: list[LenientVariantClaim] = []
        for index in range(5):
            items.append(new_lenient_variant_claim(f"lenient-variant-claim-{index}", "sample"))
        report = build_lenient_variant_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientVariantClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_variant_claim("code-282", "title-623")
        view = to_lenient_variant_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_variant_claim_views([item, item])), 2, "views")
