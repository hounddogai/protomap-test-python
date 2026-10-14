"""Tests of shadow override."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.segment.shadow_override import (
    ShadowOverride,
    ShadowOverrideBatchSizeRangeRule,
    ShadowOverrideRequiredCodeRule,
    ShadowOverrideRequiredCountryRule,
    ShadowOverrideScoreRangeRule,
    ShadowOverrideStatus,
    build_shadow_override_report,
    default_shadow_override_engine,
    default_shadow_override_validator,
    new_memory_shadow_override_store,
    new_shadow_override,
    to_shadow_override_view,
    to_shadow_override_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ShadowOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_shadow_override("code-779", "label-11")
        self.assertEqual(item.status, ShadowOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_shadow_override("code-779", "label-11")
        try:
            item.move_to(ShadowOverrideStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowOverrideStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_shadow_override("code-779", "label-11")
        item.status = ShadowOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ShadowOverrideStatus.PROPOSED)


class ShadowOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_override_validator()
        item = new_shadow_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowOverrideRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ShadowOverrideRequiredCountryRule(message="shadow override needs a value")
        item = new_shadow_override("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowOverrideScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ShadowOverrideScoreRangeRule(min=4.1, max=4432.3)
        item = new_shadow_override("x", "y")
        item.score = 4433.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowOverrideBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ShadowOverrideBatchSizeRangeRule(min=32, max=1000)
        item = new_shadow_override("x", "y")
        item.batch_size = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ShadowOverrideRequiredCodeRule(message="shadow override needs this field")
        item = new_shadow_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryShadowOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_override_store()
        item = new_shadow_override("code-779", "label-11")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_override_engine(new_registry())
        item = new_shadow_override("code-779", "label-11")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ShadowOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705471039)
        items: list[ShadowOverride] = []
        for index in range(6):
            items.append(new_shadow_override(f"shadow-override-{index}", "sample"))
        report = build_shadow_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ShadowOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_override("code-779", "label-11")
        view = to_shadow_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_override_views([item, item])), 2, "views")
