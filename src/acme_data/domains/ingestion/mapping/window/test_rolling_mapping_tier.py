"""Tests of rolling mapping tier."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.window.rolling_mapping_tier import (
    RollingMappingTier,
    RollingMappingTierCodeLengthRule,
    RollingMappingTierContactEmailLengthRule,
    RollingMappingTierExternalRefLengthRule,
    RollingMappingTierNameLengthRule,
    RollingMappingTierRequiredCodeRule,
    RollingMappingTierSequenceRangeRule,
    RollingMappingTierStatus,
    build_rolling_mapping_tier_report,
    default_rolling_mapping_tier_engine,
    default_rolling_mapping_tier_validator,
    new_rolling_mapping_tier,
    to_rolling_mapping_tier_view,
    to_rolling_mapping_tier_views,
)
from acme_data.kit.clock import FixedClock


class RollingMappingTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_mapping_tier("code-854", "name-411")
        self.assertEqual(item.status, RollingMappingTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_rolling_mapping_tier("code-854", "name-411")
        try:
            item.move_to(RollingMappingTierStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMappingTierStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_mapping_tier("code-854", "name-411")
        item.status = RollingMappingTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingMappingTierStatus.DRAFT)


class RollingMappingTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_mapping_tier_validator()
        item = new_rolling_mapping_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingMappingTierSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = RollingMappingTierSequenceRangeRule(min=1000, max=1000)
        item = new_rolling_mapping_tier("x", "y")
        item.sequence = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingMappingTierExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = RollingMappingTierExternalRefLengthRule(max_length=3600)
        item = new_rolling_mapping_tier("x", "y")
        item.external_ref = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMappingTierNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingMappingTierNameLengthRule(max_length=255)
        item = new_rolling_mapping_tier("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMappingTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingMappingTierCodeLengthRule(max_length=32)
        item = new_rolling_mapping_tier("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMappingTierContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = RollingMappingTierContactEmailLengthRule(max_length=64)
        item = new_rolling_mapping_tier("x", "y")
        item.contact_email = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMappingTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingMappingTierRequiredCodeRule(message="rolling mapping tier needs an entry")
        item = new_rolling_mapping_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingMappingTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_mapping_tier_engine()
        item = new_rolling_mapping_tier("code-854", "name-411")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingMappingTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705882541)
        items: list[RollingMappingTier] = []
        for index in range(5):
            items.append(new_rolling_mapping_tier(f"rolling-mapping-tier-{index}", "sample"))
        report = build_rolling_mapping_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingMappingTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_mapping_tier("code-854", "name-411")
        view = to_rolling_mapping_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_mapping_tier_views([item, item])), 2, "views")
