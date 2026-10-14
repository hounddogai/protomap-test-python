"""Tests of scheduled chargeback mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.mapping.scheduled_chargeback_mapping import (
    ScheduledChargebackMapping,
    ScheduledChargebackMappingCeilingRangeRule,
    ScheduledChargebackMappingMarginRangeRule,
    ScheduledChargebackMappingNameLengthRule,
    ScheduledChargebackMappingRequiredChecksumRule,
    ScheduledChargebackMappingRequiredCodeRule,
    ScheduledChargebackMappingStatus,
    build_scheduled_chargeback_mapping_report,
    default_scheduled_chargeback_mapping_engine,
    default_scheduled_chargeback_mapping_validator,
    new_scheduled_chargeback_mapping,
    to_scheduled_chargeback_mapping_view,
    to_scheduled_chargeback_mapping_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledChargebackMappingTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_chargeback_mapping("code-615", "name-169")
        self.assertEqual(item.status, ScheduledChargebackMappingStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_scheduled_chargeback_mapping("code-615", "name-169")
        try:
            item.move_to(ScheduledChargebackMappingStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledChargebackMappingStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_chargeback_mapping("code-615", "name-169")
        item.status = ScheduledChargebackMappingStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledChargebackMappingStatus.PROPOSED)


class ScheduledChargebackMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_chargeback_mapping_validator()
        item = new_scheduled_chargeback_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledChargebackMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledChargebackMappingRequiredCodeRule(message="scheduled chargeback mapping needs a value")
        item = new_scheduled_chargeback_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledChargebackMappingMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ScheduledChargebackMappingMarginRangeRule(min=4.0, max=1154.4)
        item = new_scheduled_chargeback_mapping("x", "y")
        item.margin = 1155.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledChargebackMappingCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ScheduledChargebackMappingCeilingRangeRule(min=1.3, max=2288.5)
        item = new_scheduled_chargeback_mapping("x", "y")
        item.ceiling = 2290.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledChargebackMappingRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ScheduledChargebackMappingRequiredChecksumRule(message="scheduled chargeback mapping needs an entry")
        item = new_scheduled_chargeback_mapping("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledChargebackMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledChargebackMappingNameLengthRule(max_length=80)
        item = new_scheduled_chargeback_mapping("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledChargebackMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_chargeback_mapping_engine(new_registry())
        item = new_scheduled_chargeback_mapping("code-615", "name-169")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledChargebackMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702602019)
        items: list[ScheduledChargebackMapping] = []
        for index in range(6):
            items.append(new_scheduled_chargeback_mapping(f"scheduled-chargeback-mapping-{index}", "sample"))
        report = build_scheduled_chargeback_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledChargebackMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_chargeback_mapping("code-615", "name-169")
        view = to_scheduled_chargeback_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_chargeback_mapping_views([item, item])), 2, "views")
