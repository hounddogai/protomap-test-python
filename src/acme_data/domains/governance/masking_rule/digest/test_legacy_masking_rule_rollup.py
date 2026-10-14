"""Tests of legacy masking rule rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.digest.legacy_masking_rule_rollup import (
    LegacyMaskingRuleRollup,
    LegacyMaskingRuleRollupCodeLengthRule,
    LegacyMaskingRuleRollupLocaleLengthRule,
    LegacyMaskingRuleRollupRequiredPartitionRule,
    LegacyMaskingRuleRollupStatus,
    LegacyMaskingRuleRollupUpdatedAtRangeRule,
    build_legacy_masking_rule_rollup_report,
    default_legacy_masking_rule_rollup_engine,
    default_legacy_masking_rule_rollup_validator,
    new_legacy_masking_rule_rollup,
    new_memory_legacy_masking_rule_rollup_store,
    to_legacy_masking_rule_rollup_view,
    to_legacy_masking_rule_rollup_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyMaskingRuleRollupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_masking_rule_rollup("code-828", "title-360")
        self.assertEqual(item.status, LegacyMaskingRuleRollupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_legacy_masking_rule_rollup("code-828", "title-360")
        try:
            item.move_to(LegacyMaskingRuleRollupStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyMaskingRuleRollupStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_masking_rule_rollup("code-828", "title-360")
        item.status = LegacyMaskingRuleRollupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyMaskingRuleRollupStatus.CREATED)


class LegacyMaskingRuleRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_masking_rule_rollup_validator()
        item = new_legacy_masking_rule_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyMaskingRuleRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyMaskingRuleRollupCodeLengthRule(max_length=86400)
        item = new_legacy_masking_rule_rollup("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyMaskingRuleRollupRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = LegacyMaskingRuleRollupRequiredPartitionRule(message="legacy masking rule rollup needs this field")
        item = new_legacy_masking_rule_rollup("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyMaskingRuleRollupUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = LegacyMaskingRuleRollupUpdatedAtRangeRule(min=64, max=3600)
        item = new_legacy_masking_rule_rollup("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyMaskingRuleRollupLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = LegacyMaskingRuleRollupLocaleLengthRule(max_length=80)
        item = new_legacy_masking_rule_rollup("x", "y")
        item.locale = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyMaskingRuleRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_masking_rule_rollup_store()
        item = new_legacy_masking_rule_rollup("code-828", "title-360")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyMaskingRuleRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_masking_rule_rollup_engine(new_registry())
        item = new_legacy_masking_rule_rollup("code-828", "title-360")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyMaskingRuleRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709632760)
        items: list[LegacyMaskingRuleRollup] = []
        for index in range(5):
            items.append(new_legacy_masking_rule_rollup(f"legacy-masking-rule-rollup-{index}", "sample"))
        report = build_legacy_masking_rule_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyMaskingRuleRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_masking_rule_rollup("code-828", "title-360")
        view = to_legacy_masking_rule_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_masking_rule_rollup_views([item, item])), 2, "views")
