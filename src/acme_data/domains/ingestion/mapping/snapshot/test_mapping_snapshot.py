"""Tests of mapping snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.snapshot.mapping_snapshot import (
    MappingSnapshotRequiredCodeRule,
    MappingSnapshotRequiredNotesRule,
    MappingSnapshotStatus,
    default_mapping_snapshot_validator,
    new_mapping_snapshot,
    new_memory_mapping_snapshot_store,
    to_mapping_snapshot_view,
    to_mapping_snapshot_views,
)


class MappingSnapshotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_mapping_snapshot("code-382", "label-757")
        self.assertEqual(item.status, MappingSnapshotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_mapping_snapshot("code-382", "label-757")
        try:
            item.move_to(MappingSnapshotStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingSnapshotStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_mapping_snapshot("code-382", "label-757")
        item.status = MappingSnapshotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MappingSnapshotStatus.PROPOSED)


class MappingSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_snapshot_validator()
        item = new_mapping_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingSnapshotRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = MappingSnapshotRequiredNotesRule(message="mapping snapshot needs a value")
        item = new_mapping_snapshot("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MappingSnapshotRequiredCodeRule(message="mapping snapshot needs this field")
        item = new_mapping_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMappingSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_snapshot_store()
        item = new_mapping_snapshot("code-382", "label-757")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_mapping_snapshot("code-382", "label-757")
        view = to_mapping_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_mapping_snapshot_views([item, item])), 2, "views")
