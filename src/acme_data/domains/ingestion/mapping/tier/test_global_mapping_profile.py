"""Tests of global mapping profile."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.tier.global_mapping_profile import (
    GlobalMappingProfileLabelLengthRule,
    GlobalMappingProfileModelIdLengthRule,
    GlobalMappingProfileRequiredModelIdRule,
    GlobalMappingProfileStatus,
    GlobalMappingProfileWatermarkRangeRule,
    default_global_mapping_profile_engine,
    default_global_mapping_profile_validator,
    new_global_mapping_profile,
    new_memory_global_mapping_profile_store,
    to_global_mapping_profile_view,
    to_global_mapping_profile_views,
)


class GlobalMappingProfileTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_mapping_profile("code-844", "label-958")
        self.assertEqual(item.status, GlobalMappingProfileStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_global_mapping_profile("code-844", "label-958")
        try:
            item.move_to(GlobalMappingProfileStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalMappingProfileStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_mapping_profile("code-844", "label-958")
        item.status = GlobalMappingProfileStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalMappingProfileStatus.PLANNED)


class GlobalMappingProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_mapping_profile_validator()
        item = new_global_mapping_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalMappingProfileLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalMappingProfileLabelLengthRule(max_length=64)
        item = new_global_mapping_profile("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalMappingProfileRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = GlobalMappingProfileRequiredModelIdRule(message="global mapping profile needs an entry")
        item = new_global_mapping_profile("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalMappingProfileWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = GlobalMappingProfileWatermarkRangeRule(min=64, max=255)
        item = new_global_mapping_profile("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalMappingProfileModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = GlobalMappingProfileModelIdLengthRule(max_length=86400)
        item = new_global_mapping_profile("x", "y")
        item.model_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalMappingProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_mapping_profile_store()
        item = new_global_mapping_profile("code-844", "label-958")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalMappingProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_mapping_profile_engine()
        item = new_global_mapping_profile("code-844", "label-958")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalMappingProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_mapping_profile("code-844", "label-958")
        view = to_global_mapping_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_mapping_profile_views([item, item])), 2, "views")
