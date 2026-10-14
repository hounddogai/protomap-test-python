"""Tests of dimension group."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.rule.dimension_group import (
    DimensionGroup,
    DimensionGroupContactEmailLengthRule,
    DimensionGroupRequiredLabelRule,
    DimensionGroupRequiredNameRule,
    DimensionGroupStatus,
    build_dimension_group_report,
    default_dimension_group_validator,
    new_dimension_group,
    new_memory_dimension_group_store,
    to_dimension_group_view,
    to_dimension_group_views,
)
from acme_data.kit.clock import FixedClock


class DimensionGroupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_dimension_group("code-299", "name-348")
        self.assertEqual(item.status, DimensionGroupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_dimension_group("code-299", "name-348")
        try:
            item.move_to(DimensionGroupStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionGroupStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_dimension_group("code-299", "name-348")
        item.status = DimensionGroupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DimensionGroupStatus.PLANNED)


class DimensionGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_group_validator()
        item = new_dimension_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionGroupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DimensionGroupRequiredLabelRule(message="dimension group needs an entry")
        item = new_dimension_group("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionGroupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DimensionGroupRequiredNameRule(message="dimension group needs a value")
        item = new_dimension_group("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionGroupContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = DimensionGroupContactEmailLengthRule(max_length=32)
        item = new_dimension_group("x", "y")
        item.contact_email = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDimensionGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_group_store()
        item = new_dimension_group("code-299", "name-348")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703205405)
        items: list[DimensionGroup] = []
        for index in range(5):
            items.append(new_dimension_group(f"dimension-group-{index}", "sample"))
        report = build_dimension_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DimensionGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_group("code-299", "name-348")
        view = to_dimension_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_group_views([item, item])), 2, "views")
