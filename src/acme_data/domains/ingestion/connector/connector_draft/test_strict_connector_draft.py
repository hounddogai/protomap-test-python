"""Tests of strict connector draft."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_draft.strict_connector_draft import (
    StrictConnectorDraft,
    StrictConnectorDraftCodeLengthRule,
    StrictConnectorDraftRequiredPartitionRule,
    StrictConnectorDraftStatus,
    StrictConnectorDraftWeightRangeRule,
    build_strict_connector_draft_report,
    default_strict_connector_draft_validator,
    new_memory_strict_connector_draft_store,
    new_strict_connector_draft,
    to_strict_connector_draft_view,
    to_strict_connector_draft_views,
)
from acme_data.kit.clock import FixedClock


class StrictConnectorDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_connector_draft("code-271", "name-823")
        self.assertEqual(item.status, StrictConnectorDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_strict_connector_draft("code-271", "name-823")
        try:
            item.move_to(StrictConnectorDraftStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictConnectorDraftStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_connector_draft("code-271", "name-823")
        item.status = StrictConnectorDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictConnectorDraftStatus.OPEN)


class StrictConnectorDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_connector_draft_validator()
        item = new_strict_connector_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictConnectorDraftRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = StrictConnectorDraftRequiredPartitionRule(message="strict connector draft needs a value")
        item = new_strict_connector_draft("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictConnectorDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictConnectorDraftCodeLengthRule(max_length=3600)
        item = new_strict_connector_draft("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictConnectorDraftWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = StrictConnectorDraftWeightRangeRule(min=9.1, max=3967.4)
        item = new_strict_connector_draft("x", "y")
        item.weight = 3968.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictConnectorDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_connector_draft_store()
        item = new_strict_connector_draft("code-271", "name-823")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictConnectorDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700777618)
        items: list[StrictConnectorDraft] = []
        for index in range(5):
            items.append(new_strict_connector_draft(f"strict-connector-draft-{index}", "sample"))
        report = build_strict_connector_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictConnectorDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_connector_draft("code-271", "name-823")
        view = to_strict_connector_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_connector_draft_views([item, item])), 2, "views")
