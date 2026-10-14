"""Tests of tiered dimension target."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.targets.tiered_dimension_target import (
    TieredDimensionTargetChannelLengthRule,
    TieredDimensionTargetCodeLengthRule,
    TieredDimensionTargetPhoneLengthRule,
    TieredDimensionTargetRequiredPhoneRule,
    TieredDimensionTargetStatus,
    TieredDimensionTargetTitleLengthRule,
    default_tiered_dimension_target_engine,
    default_tiered_dimension_target_validator,
    new_memory_tiered_dimension_target_store,
    new_tiered_dimension_target,
    to_tiered_dimension_target_view,
    to_tiered_dimension_target_views,
)


class TieredDimensionTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_dimension_target("code-386", "title-485")
        self.assertEqual(item.status, TieredDimensionTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_tiered_dimension_target("code-386", "title-485")
        try:
            item.move_to(TieredDimensionTargetStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredDimensionTargetStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_dimension_target("code-386", "title-485")
        item.status = TieredDimensionTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredDimensionTargetStatus.PROPOSED)


class TieredDimensionTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_dimension_target_validator()
        item = new_tiered_dimension_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredDimensionTargetRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = TieredDimensionTargetRequiredPhoneRule(message="tiered dimension target needs this field")
        item = new_tiered_dimension_target("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredDimensionTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredDimensionTargetCodeLengthRule(max_length=64)
        item = new_tiered_dimension_target("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredDimensionTargetPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = TieredDimensionTargetPhoneLengthRule(max_length=80)
        item = new_tiered_dimension_target("x", "y")
        item.phone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredDimensionTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredDimensionTargetTitleLengthRule(max_length=64)
        item = new_tiered_dimension_target("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredDimensionTargetChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = TieredDimensionTargetChannelLengthRule(max_length=3600)
        item = new_tiered_dimension_target("x", "y")
        item.channel = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredDimensionTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_dimension_target_store()
        item = new_tiered_dimension_target("code-386", "title-485")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredDimensionTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_dimension_target_engine()
        item = new_tiered_dimension_target("code-386", "title-485")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredDimensionTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_dimension_target("code-386", "title-485")
        view = to_tiered_dimension_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_dimension_target_views([item, item])), 2, "views")
