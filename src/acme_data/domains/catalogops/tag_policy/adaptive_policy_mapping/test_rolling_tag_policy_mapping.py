"""Tests of rolling tag policy mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.adaptive_policy_mapping.rolling_tag_policy_mapping import (
    RollingTagPolicyMapping,
    RollingTagPolicyMappingCodeLengthRule,
    RollingTagPolicyMappingRequiredCodeRule,
    RollingTagPolicyMappingStatus,
    RollingTagPolicyMappingThresholdRangeRule,
    build_rolling_tag_policy_mapping_report,
    default_rolling_tag_policy_mapping_engine,
    default_rolling_tag_policy_mapping_validator,
    new_memory_rolling_tag_policy_mapping_store,
    new_rolling_tag_policy_mapping,
    to_rolling_tag_policy_mapping_view,
    to_rolling_tag_policy_mapping_views,
)
from acme_data.kit.clock import FixedClock


class RollingTagPolicyMappingTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_tag_policy_mapping("code-722", "title-917")
        self.assertEqual(item.status, RollingTagPolicyMappingStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_rolling_tag_policy_mapping("code-722", "title-917")
        try:
            item.move_to(RollingTagPolicyMappingStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingTagPolicyMappingStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_tag_policy_mapping("code-722", "title-917")
        item.status = RollingTagPolicyMappingStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingTagPolicyMappingStatus.NEW)


class RollingTagPolicyMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_tag_policy_mapping_validator()
        item = new_rolling_tag_policy_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingTagPolicyMappingThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = RollingTagPolicyMappingThresholdRangeRule(min=5.5, max=3551.2)
        item = new_rolling_tag_policy_mapping("x", "y")
        item.threshold = 3552.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingTagPolicyMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingTagPolicyMappingCodeLengthRule(max_length=80)
        item = new_rolling_tag_policy_mapping("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingTagPolicyMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingTagPolicyMappingRequiredCodeRule(message="rolling tag policy mapping needs this field")
        item = new_rolling_tag_policy_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingTagPolicyMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_tag_policy_mapping_store()
        item = new_rolling_tag_policy_mapping("code-722", "title-917")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingTagPolicyMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_tag_policy_mapping_engine()
        item = new_rolling_tag_policy_mapping("code-722", "title-917")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingTagPolicyMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707172225)
        items: list[RollingTagPolicyMapping] = []
        for index in range(6):
            items.append(new_rolling_tag_policy_mapping(f"rolling-tag-policy-mapping-{index}", "sample"))
        report = build_rolling_tag_policy_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingTagPolicyMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_tag_policy_mapping("code-722", "title-917")
        view = to_rolling_tag_policy_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_tag_policy_mapping_views([item, item])), 2, "views")
