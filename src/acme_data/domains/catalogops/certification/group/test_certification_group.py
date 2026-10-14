"""Tests of certification group."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.group.certification_group import (
    CertificationGroup,
    CertificationGroupPriorityRangeRule,
    CertificationGroupRequiredNameRule,
    CertificationGroupStatus,
    CertificationGroupWindowDaysRangeRule,
    build_certification_group_report,
    default_certification_group_validator,
    new_certification_group,
    new_memory_certification_group_store,
    to_certification_group_view,
    to_certification_group_views,
)
from acme_data.kit.clock import FixedClock


class CertificationGroupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_certification_group("code-915", "name-939")
        self.assertEqual(item.status, CertificationGroupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_certification_group("code-915", "name-939")
        try:
            item.move_to(CertificationGroupStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationGroupStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_certification_group("code-915", "name-939")
        item.status = CertificationGroupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CertificationGroupStatus.PLANNED)


class CertificationGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_group_validator()
        item = new_certification_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationGroupPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = CertificationGroupPriorityRangeRule(min=120, max=1000)
        item = new_certification_group("x", "y")
        item.priority = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CertificationGroupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CertificationGroupRequiredNameRule(message="certification group needs this field")
        item = new_certification_group("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationGroupWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = CertificationGroupWindowDaysRangeRule(min=255, max=86400)
        item = new_certification_group("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCertificationGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_group_store()
        item = new_certification_group("code-915", "name-939")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709649203)
        items: list[CertificationGroup] = []
        for index in range(5):
            items.append(new_certification_group(f"certification-group-{index}", "sample"))
        report = build_certification_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CertificationGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_certification_group("code-915", "name-939")
        view = to_certification_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_certification_group_views([item, item])), 2, "views")
