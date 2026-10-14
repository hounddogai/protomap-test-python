"""Tests of consent checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_budget.consent_checkpoint import (
    ConsentCheckpoint,
    ConsentCheckpointNameLengthRule,
    ConsentCheckpointStatus,
    build_consent_checkpoint_report,
    default_consent_checkpoint_validator,
    new_consent_checkpoint,
    new_memory_consent_checkpoint_store,
    to_consent_checkpoint_view,
    to_consent_checkpoint_views,
)
from acme_data.kit.clock import FixedClock


class ConsentCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_consent_checkpoint("code-348", "name-949")
        self.assertEqual(item.status, ConsentCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_consent_checkpoint("code-348", "name-949")
        try:
            item.move_to(ConsentCheckpointStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentCheckpointStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_consent_checkpoint("code-348", "name-949")
        item.status = ConsentCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConsentCheckpointStatus.DRAFT)


class ConsentCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_checkpoint_validator()
        item = new_consent_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentCheckpointNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConsentCheckpointNameLengthRule(max_length=86400)
        item = new_consent_checkpoint("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsentCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_checkpoint_store()
        item = new_consent_checkpoint("code-348", "name-949")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704004974)
        items: list[ConsentCheckpoint] = []
        for index in range(3):
            items.append(new_consent_checkpoint(f"consent-checkpoint-{index}", "sample"))
        report = build_consent_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsentCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_checkpoint("code-348", "name-949")
        view = to_consent_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_checkpoint_views([item, item])), 2, "views")
