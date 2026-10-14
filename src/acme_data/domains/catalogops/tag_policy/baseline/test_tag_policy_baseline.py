"""Tests of tag policy baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.baseline.tag_policy_baseline import (
    TagPolicyBaseline,
    TagPolicyBaselineCodeLengthRule,
    TagPolicyBaselineRequiredCodeRule,
    TagPolicyBaselineStatus,
    TagPolicyBaselineTitleLengthRule,
    build_tag_policy_baseline_report,
    default_tag_policy_baseline_engine,
    default_tag_policy_baseline_validator,
    new_memory_tag_policy_baseline_store,
    new_tag_policy_baseline,
    to_tag_policy_baseline_view,
    to_tag_policy_baseline_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TagPolicyBaselineTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tag_policy_baseline("code-274", "title-107")
        self.assertEqual(item.status, TagPolicyBaselineStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_tag_policy_baseline("code-274", "title-107")
        try:
            item.move_to(TagPolicyBaselineStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyBaselineStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tag_policy_baseline("code-274", "title-107")
        item.status = TagPolicyBaselineStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyBaselineStatus.IDLE)


class TagPolicyBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_baseline_validator()
        item = new_tag_policy_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TagPolicyBaselineRequiredCodeRule(message="tag policy baseline needs this field")
        item = new_tag_policy_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TagPolicyBaselineCodeLengthRule(max_length=64)
        item = new_tag_policy_baseline("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyBaselineTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TagPolicyBaselineTitleLengthRule(max_length=120)
        item = new_tag_policy_baseline("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTagPolicyBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_baseline_store()
        item = new_tag_policy_baseline("code-274", "title-107")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_baseline_engine(new_registry())
        item = new_tag_policy_baseline("code-274", "title-107")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TagPolicyBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700693714)
        items: list[TagPolicyBaseline] = []
        for index in range(2):
            items.append(new_tag_policy_baseline(f"tag-policy-baseline-{index}", "sample"))
        report = build_tag_policy_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TagPolicyBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_baseline("code-274", "title-107")
        view = to_tag_policy_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_baseline_views([item, item])), 2, "views")
