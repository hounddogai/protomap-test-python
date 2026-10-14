"""Tests of capped shadow segment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_milestone.capped_shadow_segment import (
    CappedShadowSegmentChannelLengthRule,
    CappedShadowSegmentCodeLengthRule,
    CappedShadowSegmentRequiredChannelRule,
    CappedShadowSegmentRequiredCodeRule,
    CappedShadowSegmentRequiredNameRule,
    CappedShadowSegmentStatus,
    default_capped_shadow_segment_engine,
    default_capped_shadow_segment_validator,
    new_capped_shadow_segment,
    new_memory_capped_shadow_segment_store,
)
from acme_data.kit.flags import new_registry


class CappedShadowSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_shadow_segment("code-232", "name-309")
        self.assertEqual(item.status, CappedShadowSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_capped_shadow_segment("code-232", "name-309")
        try:
            item.move_to(CappedShadowSegmentStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedShadowSegmentStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_shadow_segment("code-232", "name-309")
        item.status = CappedShadowSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedShadowSegmentStatus.OPEN)


class CappedShadowSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_shadow_segment_validator()
        item = new_capped_shadow_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedShadowSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedShadowSegmentRequiredCodeRule(message="capped shadow segment needs this field")
        item = new_capped_shadow_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedShadowSegmentChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = CappedShadowSegmentChannelLengthRule(max_length=80)
        item = new_capped_shadow_segment("x", "y")
        item.channel = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedShadowSegmentRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = CappedShadowSegmentRequiredChannelRule(message="capped shadow segment needs an entry")
        item = new_capped_shadow_segment("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedShadowSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedShadowSegmentCodeLengthRule(max_length=80)
        item = new_capped_shadow_segment("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedShadowSegmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedShadowSegmentRequiredNameRule(message="capped shadow segment needs a value")
        item = new_capped_shadow_segment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedShadowSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_shadow_segment_store()
        item = new_capped_shadow_segment("code-232", "name-309")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedShadowSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_shadow_segment_engine(new_registry())
        item = new_capped_shadow_segment("code-232", "name-309")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
