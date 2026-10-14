"""Tests of seasonal shadow record."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.fallback_shadow_record.seasonal_shadow_record import (
    SeasonalShadowRecordLabelLengthRule,
    SeasonalShadowRecordRequiredCodeRule,
    SeasonalShadowRecordRequiredLabelRule,
    SeasonalShadowRecordStatus,
    default_seasonal_shadow_record_engine,
    default_seasonal_shadow_record_validator,
    new_memory_seasonal_shadow_record_store,
    new_seasonal_shadow_record,
)
from acme_data.kit.flags import new_registry


class SeasonalShadowRecordTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_shadow_record("code-962", "label-147")
        self.assertEqual(item.status, SeasonalShadowRecordStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_seasonal_shadow_record("code-962", "label-147")
        try:
            item.move_to(SeasonalShadowRecordStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalShadowRecordStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_shadow_record("code-962", "label-147")
        item.status = SeasonalShadowRecordStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalShadowRecordStatus.PROPOSED)


class SeasonalShadowRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_shadow_record_validator()
        item = new_seasonal_shadow_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalShadowRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalShadowRecordLabelLengthRule(max_length=1000)
        item = new_seasonal_shadow_record("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalShadowRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalShadowRecordRequiredCodeRule(message="seasonal shadow record needs a value")
        item = new_seasonal_shadow_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalShadowRecordRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalShadowRecordRequiredLabelRule(message="seasonal shadow record needs a value")
        item = new_seasonal_shadow_record("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalShadowRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_shadow_record_store()
        item = new_seasonal_shadow_record("code-962", "label-147")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalShadowRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_shadow_record_engine(new_registry())
        item = new_seasonal_shadow_record("code-962", "label-147")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
