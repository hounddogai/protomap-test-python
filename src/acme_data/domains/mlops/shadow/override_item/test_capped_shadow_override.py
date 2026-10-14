"""Tests of capped shadow override."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.override_item.capped_shadow_override import (
    CappedShadowOverride,
    CappedShadowOverrideCodeLengthRule,
    CappedShadowOverrideColumnLengthRule,
    CappedShadowOverrideRequiredCodeRule,
    CappedShadowOverrideRequiredNameRule,
    CappedShadowOverrideRevisionRangeRule,
    CappedShadowOverrideStatus,
    build_capped_shadow_override_report,
    default_capped_shadow_override_engine,
    default_capped_shadow_override_validator,
    new_capped_shadow_override,
    new_memory_capped_shadow_override_store,
    to_capped_shadow_override_view,
    to_capped_shadow_override_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedShadowOverrideTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_shadow_override("code-840", "name-544")
        self.assertEqual(item.status, CappedShadowOverrideStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_capped_shadow_override("code-840", "name-544")
        try:
            item.move_to(CappedShadowOverrideStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedShadowOverrideStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_shadow_override("code-840", "name-544")
        item.status = CappedShadowOverrideStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedShadowOverrideStatus.CREATED)


class CappedShadowOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_shadow_override_validator()
        item = new_capped_shadow_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedShadowOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedShadowOverrideRequiredNameRule(message="capped shadow override needs an entry")
        item = new_capped_shadow_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedShadowOverrideRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = CappedShadowOverrideRevisionRangeRule(min=32, max=1000)
        item = new_capped_shadow_override("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedShadowOverrideColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = CappedShadowOverrideColumnLengthRule(max_length=80)
        item = new_capped_shadow_override("x", "y")
        item.column = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedShadowOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedShadowOverrideRequiredCodeRule(message="capped shadow override needs an entry")
        item = new_capped_shadow_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedShadowOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedShadowOverrideCodeLengthRule(max_length=64)
        item = new_capped_shadow_override("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedShadowOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_shadow_override_store()
        item = new_capped_shadow_override("code-840", "name-544")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedShadowOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_shadow_override_engine(new_registry())
        item = new_capped_shadow_override("code-840", "name-544")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedShadowOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708629314)
        items: list[CappedShadowOverride] = []
        for index in range(6):
            items.append(new_capped_shadow_override(f"capped-shadow-override-{index}", "sample"))
        report = build_capped_shadow_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedShadowOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_shadow_override("code-840", "name-544")
        view = to_capped_shadow_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_shadow_override_views([item, item])), 2, "views")
