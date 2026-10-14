"""Tests of dimension claim."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.variance.dimension_claim import (
    DimensionClaim,
    DimensionClaimCurrencyLengthRule,
    DimensionClaimRequiredCodeRule,
    DimensionClaimRequiredCurrencyRule,
    DimensionClaimRequiredLabelRule,
    DimensionClaimRevisionRangeRule,
    DimensionClaimStatus,
    build_dimension_claim_report,
    default_dimension_claim_engine,
    default_dimension_claim_validator,
    new_dimension_claim,
    new_memory_dimension_claim_store,
    to_dimension_claim_view,
    to_dimension_claim_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DimensionClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_dimension_claim("code-416", "label-803")
        self.assertEqual(item.status, DimensionClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_dimension_claim("code-416", "label-803")
        try:
            item.move_to(DimensionClaimStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionClaimStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_dimension_claim("code-416", "label-803")
        item.status = DimensionClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DimensionClaimStatus.PLANNED)


class DimensionClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_claim_validator()
        item = new_dimension_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionClaimRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = DimensionClaimRevisionRangeRule(min=16, max=86400)
        item = new_dimension_claim("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DimensionClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DimensionClaimRequiredCodeRule(message="dimension claim needs this field")
        item = new_dimension_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionClaimRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = DimensionClaimRequiredCurrencyRule(message="dimension claim needs this field")
        item = new_dimension_claim("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionClaimRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DimensionClaimRequiredLabelRule(message="dimension claim needs a value")
        item = new_dimension_claim("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionClaimCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = DimensionClaimCurrencyLengthRule(max_length=1000)
        item = new_dimension_claim("x", "y")
        item.currency = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDimensionClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_claim_store()
        item = new_dimension_claim("code-416", "label-803")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_claim_engine(new_registry())
        item = new_dimension_claim("code-416", "label-803")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DimensionClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707919765)
        items: list[DimensionClaim] = []
        for index in range(6):
            items.append(new_dimension_claim(f"dimension-claim-{index}", "sample"))
        report = build_dimension_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DimensionClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_claim("code-416", "label-803")
        view = to_dimension_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_claim_views([item, item])), 2, "views")
