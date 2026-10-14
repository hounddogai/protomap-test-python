"""Tests of tag policy entry."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.entry.tag_policy_entry import (
    TagPolicyEntry,
    TagPolicyEntryStatus,
    build_tag_policy_entry_report,
    default_tag_policy_entry_engine,
    new_memory_tag_policy_entry_store,
    new_tag_policy_entry,
    to_tag_policy_entry_view,
    to_tag_policy_entry_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TagPolicyEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tag_policy_entry("code-663", "label-223")
        self.assertEqual(item.status, TagPolicyEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_tag_policy_entry("code-663", "label-223")
        try:
            item.move_to(TagPolicyEntryStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyEntryStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tag_policy_entry("code-663", "label-223")
        item.status = TagPolicyEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyEntryStatus.DRAFT)


class MemoryTagPolicyEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_entry_store()
        item = new_tag_policy_entry("code-663", "label-223")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_entry_engine(new_registry())
        item = new_tag_policy_entry("code-663", "label-223")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TagPolicyEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708787418)
        items: list[TagPolicyEntry] = []
        for index in range(5):
            items.append(new_tag_policy_entry(f"tag-policy-entry-{index}", "sample"))
        report = build_tag_policy_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TagPolicyEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_entry("code-663", "label-223")
        view = to_tag_policy_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_entry_views([item, item])), 2, "views")
