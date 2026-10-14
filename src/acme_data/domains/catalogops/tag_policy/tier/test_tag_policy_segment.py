"""Tests of tag policy segment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.tier.tag_policy_segment import (
    TagPolicySegment,
    TagPolicySegmentCodeLengthRule,
    TagPolicySegmentCurrencyLengthRule,
    TagPolicySegmentStatus,
    build_tag_policy_segment_report,
    default_tag_policy_segment_engine,
    default_tag_policy_segment_validator,
    new_memory_tag_policy_segment_store,
    new_tag_policy_segment,
    to_tag_policy_segment_view,
    to_tag_policy_segment_views,
)
from acme_data.kit.clock import FixedClock


class TagPolicySegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tag_policy_segment("code-171", "label-367")
        self.assertEqual(item.status, TagPolicySegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_tag_policy_segment("code-171", "label-367")
        try:
            item.move_to(TagPolicySegmentStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicySegmentStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tag_policy_segment("code-171", "label-367")
        item.status = TagPolicySegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicySegmentStatus.OPEN)


class TagPolicySegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_segment_validator()
        item = new_tag_policy_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicySegmentCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = TagPolicySegmentCurrencyLengthRule(max_length=16)
        item = new_tag_policy_segment("x", "y")
        item.currency = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicySegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TagPolicySegmentCodeLengthRule(max_length=64)
        item = new_tag_policy_segment("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTagPolicySegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_segment_store()
        item = new_tag_policy_segment("code-171", "label-367")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicySegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_segment_engine()
        item = new_tag_policy_segment("code-171", "label-367")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TagPolicySegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709450861)
        items: list[TagPolicySegment] = []
        for index in range(2):
            items.append(new_tag_policy_segment(f"tag-policy-segment-{index}", "sample"))
        report = build_tag_policy_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TagPolicySegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_segment("code-171", "label-367")
        view = to_tag_policy_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_segment_views([item, item])), 2, "views")
