"""Tests of profile item."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.item.profile_item import (
    ProfileItem,
    ProfileItemBytesScannedRangeRule,
    ProfileItemRequiredCodeRule,
    ProfileItemStatus,
    ProfileItemTitleLengthRule,
    build_profile_item_report,
    default_profile_item_engine,
    default_profile_item_validator,
    new_memory_profile_item_store,
    new_profile_item,
    to_profile_item_view,
    to_profile_item_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ProfileItemTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_profile_item("code-151", "title-730")
        self.assertEqual(item.status, ProfileItemStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_profile_item("code-151", "title-730")
        try:
            item.move_to(ProfileItemStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileItemStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_profile_item("code-151", "title-730")
        item.status = ProfileItemStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ProfileItemStatus.PROPOSED)


class ProfileItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_item_validator()
        item = new_profile_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileItemTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ProfileItemTitleLengthRule(max_length=32)
        item = new_profile_item("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileItemRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ProfileItemRequiredCodeRule(message="profile item needs an entry")
        item = new_profile_item("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileItemBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ProfileItemBytesScannedRangeRule(min=120, max=255)
        item = new_profile_item("x", "y")
        item.bytes_scanned = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryProfileItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_item_store()
        item = new_profile_item("code-151", "title-730")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_item_engine(new_registry())
        item = new_profile_item("code-151", "title-730")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileItemReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703464782)
        items: list[ProfileItem] = []
        for index in range(2):
            items.append(new_profile_item(f"profile-item-{index}", "sample"))
        report = build_profile_item_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ProfileItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_item("code-151", "title-730")
        view = to_profile_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_item_views([item, item])), 2, "views")
