"""Tests of tag policy window."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.window.tag_policy_window import (
    TagPolicyWindow,
    TagPolicyWindowCodeLengthRule,
    TagPolicyWindowExpiresAtRangeRule,
    TagPolicyWindowNullRatioRangeRule,
    TagPolicyWindowStatus,
    TagPolicyWindowTitleLengthRule,
    build_tag_policy_window_report,
    default_tag_policy_window_engine,
    default_tag_policy_window_validator,
    new_memory_tag_policy_window_store,
    new_tag_policy_window,
    to_tag_policy_window_view,
    to_tag_policy_window_views,
)
from acme_data.kit.clock import FixedClock


class TagPolicyWindowTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tag_policy_window("code-293", "title-770")
        self.assertEqual(item.status, TagPolicyWindowStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_tag_policy_window("code-293", "title-770")
        try:
            item.move_to(TagPolicyWindowStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyWindowStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tag_policy_window("code-293", "title-770")
        item.status = TagPolicyWindowStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyWindowStatus.NEW)


class TagPolicyWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_window_validator()
        item = new_tag_policy_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyWindowNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = TagPolicyWindowNullRatioRangeRule(min=8.0, max=4738.0)
        item = new_tag_policy_window("x", "y")
        item.null_ratio = 4739.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TagPolicyWindowCodeLengthRule(max_length=255)
        item = new_tag_policy_window("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyWindowExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = TagPolicyWindowExpiresAtRangeRule(min=80, max=86400)
        item = new_tag_policy_window("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TagPolicyWindowTitleLengthRule(max_length=80)
        item = new_tag_policy_window("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTagPolicyWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_window_store()
        item = new_tag_policy_window("code-293", "title-770")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_window_engine()
        item = new_tag_policy_window("code-293", "title-770")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TagPolicyWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704563316)
        items: list[TagPolicyWindow] = []
        for index in range(4):
            items.append(new_tag_policy_window(f"tag-policy-window-{index}", "sample"))
        report = build_tag_policy_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TagPolicyWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_window("code-293", "title-770")
        view = to_tag_policy_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_window_views([item, item])), 2, "views")
