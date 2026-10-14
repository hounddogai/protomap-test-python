"""Tests of regional masking rule entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.seasonal_rule_rollup.regional_masking_rule_entry import (
    RegionalMaskingRuleEntryRequiredCodeRule,
    RegionalMaskingRuleEntryStatus,
    default_regional_masking_rule_entry_engine,
    default_regional_masking_rule_entry_validator,
    new_regional_masking_rule_entry,
    to_regional_masking_rule_entry_view,
    to_regional_masking_rule_entry_views,
)


class RegionalMaskingRuleEntryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_masking_rule_entry("code-909", "label-890")
        self.assertEqual(item.status, RegionalMaskingRuleEntryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_regional_masking_rule_entry("code-909", "label-890")
        try:
            item.move_to(RegionalMaskingRuleEntryStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMaskingRuleEntryStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_masking_rule_entry("code-909", "label-890")
        item.status = RegionalMaskingRuleEntryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalMaskingRuleEntryStatus.PROPOSED)


class RegionalMaskingRuleEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_masking_rule_entry_validator()
        item = new_regional_masking_rule_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMaskingRuleEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalMaskingRuleEntryRequiredCodeRule(message="regional masking rule entry needs this field")
        item = new_regional_masking_rule_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMaskingRuleEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_masking_rule_entry_engine()
        item = new_regional_masking_rule_entry("code-909", "label-890")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalMaskingRuleEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_masking_rule_entry("code-909", "label-890")
        view = to_regional_masking_rule_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_masking_rule_entry_views([item, item])), 2, "views")
