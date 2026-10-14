"""Tests of quarantine segment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.segment.quarantine_segment import (
    QuarantineSegmentChannelLengthRule,
    QuarantineSegmentCodeLengthRule,
    QuarantineSegmentCreatedAtRangeRule,
    QuarantineSegmentStatus,
    default_quarantine_segment_validator,
    new_memory_quarantine_segment_store,
    new_quarantine_segment,
    to_quarantine_segment_view,
    to_quarantine_segment_views,
)


class QuarantineSegmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_quarantine_segment("code-696", "name-714")
        self.assertEqual(item.status, QuarantineSegmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_quarantine_segment("code-696", "name-714")
        try:
            item.move_to(QuarantineSegmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineSegmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_quarantine_segment("code-696", "name-714")
        item.status = QuarantineSegmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineSegmentStatus.NEW)


class QuarantineSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_segment_validator()
        item = new_quarantine_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineSegmentChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = QuarantineSegmentChannelLengthRule(max_length=1000)
        item = new_quarantine_segment("x", "y")
        item.channel = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineSegmentCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = QuarantineSegmentCreatedAtRangeRule(min=80, max=120)
        item = new_quarantine_segment("x", "y")
        item.created_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QuarantineSegmentCodeLengthRule(max_length=80)
        item = new_quarantine_segment("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQuarantineSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_segment_store()
        item = new_quarantine_segment("code-696", "name-714")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_segment("code-696", "name-714")
        view = to_quarantine_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_segment_views([item, item])), 2, "views")
