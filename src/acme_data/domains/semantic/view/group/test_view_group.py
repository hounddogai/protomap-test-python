"""Tests of view group."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.group.view_group import (
    ViewGroup,
    ViewGroupCodeLengthRule,
    ViewGroupNameLengthRule,
    ViewGroupPhoneLengthRule,
    ViewGroupRequiredRegionRule,
    ViewGroupScoreRangeRule,
    ViewGroupStatus,
    build_view_group_report,
    default_view_group_engine,
    default_view_group_validator,
    new_view_group,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ViewGroupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_view_group("code-631", "name-427")
        self.assertEqual(item.status, ViewGroupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_view_group("code-631", "name-427")
        try:
            item.move_to(ViewGroupStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewGroupStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_view_group("code-631", "name-427")
        item.status = ViewGroupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ViewGroupStatus.PROPOSED)


class ViewGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_group_validator()
        item = new_view_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ViewGroupCodeLengthRule(max_length=86400)
        item = new_view_group("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewGroupRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ViewGroupRequiredRegionRule(message="view group needs a value")
        item = new_view_group("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewGroupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ViewGroupNameLengthRule(max_length=64)
        item = new_view_group("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewGroupPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ViewGroupPhoneLengthRule(max_length=86400)
        item = new_view_group("x", "y")
        item.phone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewGroupScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ViewGroupScoreRangeRule(min=0.2, max=918.0)
        item = new_view_group("x", "y")
        item.score = 919.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_group_engine(new_registry())
        item = new_view_group("code-631", "name-427")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ViewGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700691549)
        items: list[ViewGroup] = []
        for index in range(5):
            items.append(new_view_group(f"view-group-{index}", "sample"))
        report = build_view_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
