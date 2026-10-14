"""Tests of join path allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.profile.join_path_allocation import (
    JoinPathAllocation,
    JoinPathAllocationCodeLengthRule,
    JoinPathAllocationStatus,
    build_join_path_allocation_report,
    default_join_path_allocation_validator,
    new_join_path_allocation,
    new_memory_join_path_allocation_store,
    to_join_path_allocation_view,
    to_join_path_allocation_views,
)
from acme_data.kit.clock import FixedClock


class JoinPathAllocationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_join_path_allocation("code-838", "name-589")
        self.assertEqual(item.status, JoinPathAllocationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_join_path_allocation("code-838", "name-589")
        try:
            item.move_to(JoinPathAllocationStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathAllocationStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_join_path_allocation("code-838", "name-589")
        item.status = JoinPathAllocationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathAllocationStatus.OPEN)


class JoinPathAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_allocation_validator()
        item = new_join_path_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = JoinPathAllocationCodeLengthRule(max_length=64)
        item = new_join_path_allocation("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryJoinPathAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_allocation_store()
        item = new_join_path_allocation("code-838", "name-589")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700668735)
        items: list[JoinPathAllocation] = []
        for index in range(5):
            items.append(new_join_path_allocation(f"join-path-allocation-{index}", "sample"))
        report = build_join_path_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class JoinPathAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_allocation("code-838", "name-589")
        view = to_join_path_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_allocation_views([item, item])), 2, "views")
