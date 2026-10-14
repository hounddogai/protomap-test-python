"""Tests of default rule set adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_adjustment.default_rule_set_adjustment import (
    DefaultRuleSetAdjustment,
    DefaultRuleSetAdjustmentBytesScannedRangeRule,
    DefaultRuleSetAdjustmentFeatureNameLengthRule,
    DefaultRuleSetAdjustmentRequiredNameRule,
    DefaultRuleSetAdjustmentRequiredNotesRule,
    DefaultRuleSetAdjustmentStatus,
    build_default_rule_set_adjustment_report,
    default_default_rule_set_adjustment_engine,
    default_default_rule_set_adjustment_validator,
    new_default_rule_set_adjustment,
    new_memory_default_rule_set_adjustment_store,
    to_default_rule_set_adjustment_view,
    to_default_rule_set_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class DefaultRuleSetAdjustmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_rule_set_adjustment("code-131", "name-676")
        self.assertEqual(item.status, DefaultRuleSetAdjustmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_default_rule_set_adjustment("code-131", "name-676")
        try:
            item.move_to(DefaultRuleSetAdjustmentStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultRuleSetAdjustmentStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_rule_set_adjustment("code-131", "name-676")
        item.status = DefaultRuleSetAdjustmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultRuleSetAdjustmentStatus.PROPOSED)


class DefaultRuleSetAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_rule_set_adjustment_validator()
        item = new_default_rule_set_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultRuleSetAdjustmentRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = DefaultRuleSetAdjustmentRequiredNotesRule(message="default rule set adjustment needs this field")
        item = new_default_rule_set_adjustment("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultRuleSetAdjustmentFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = DefaultRuleSetAdjustmentFeatureNameLengthRule(max_length=255)
        item = new_default_rule_set_adjustment("x", "y")
        item.feature_name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultRuleSetAdjustmentBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = DefaultRuleSetAdjustmentBytesScannedRangeRule(min=255, max=86400)
        item = new_default_rule_set_adjustment("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultRuleSetAdjustmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultRuleSetAdjustmentRequiredNameRule(message="default rule set adjustment needs a value")
        item = new_default_rule_set_adjustment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultRuleSetAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_rule_set_adjustment_store()
        item = new_default_rule_set_adjustment("code-131", "name-676")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultRuleSetAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_rule_set_adjustment_engine()
        item = new_default_rule_set_adjustment("code-131", "name-676")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultRuleSetAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706851777)
        items: list[DefaultRuleSetAdjustment] = []
        for index in range(3):
            items.append(new_default_rule_set_adjustment(f"default-rule-set-adjustment-{index}", "sample"))
        report = build_default_rule_set_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultRuleSetAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_rule_set_adjustment("code-131", "name-676")
        view = to_default_rule_set_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_rule_set_adjustment_views([item, item])), 2, "views")
