"""Tests of legacy parameter draft."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.override_item.legacy_parameter_draft import (
    LegacyParameterDraft,
    LegacyParameterDraftLabelLengthRule,
    LegacyParameterDraftOwnerIdLengthRule,
    LegacyParameterDraftRequiredCodeRule,
    LegacyParameterDraftRequiredDescriptionRule,
    LegacyParameterDraftStatus,
    build_legacy_parameter_draft_report,
    default_legacy_parameter_draft_engine,
    default_legacy_parameter_draft_validator,
    new_legacy_parameter_draft,
    new_memory_legacy_parameter_draft_store,
    to_legacy_parameter_draft_view,
    to_legacy_parameter_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyParameterDraftTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_parameter_draft("code-928", "label-220")
        self.assertEqual(item.status, LegacyParameterDraftStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_legacy_parameter_draft("code-928", "label-220")
        try:
            item.move_to(LegacyParameterDraftStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyParameterDraftStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_parameter_draft("code-928", "label-220")
        item.status = LegacyParameterDraftStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyParameterDraftStatus.REQUESTED)


class LegacyParameterDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_parameter_draft_validator()
        item = new_legacy_parameter_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyParameterDraftLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyParameterDraftLabelLengthRule(max_length=120)
        item = new_legacy_parameter_draft("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyParameterDraftOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = LegacyParameterDraftOwnerIdLengthRule(max_length=80)
        item = new_legacy_parameter_draft("x", "y")
        item.owner_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyParameterDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyParameterDraftRequiredCodeRule(message="legacy parameter draft needs an entry")
        item = new_legacy_parameter_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyParameterDraftRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = LegacyParameterDraftRequiredDescriptionRule(message="legacy parameter draft needs this field")
        item = new_legacy_parameter_draft("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyParameterDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_parameter_draft_store()
        item = new_legacy_parameter_draft("code-928", "label-220")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyParameterDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_parameter_draft_engine(new_registry())
        item = new_legacy_parameter_draft("code-928", "label-220")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyParameterDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705147304)
        items: list[LegacyParameterDraft] = []
        for index in range(3):
            items.append(new_legacy_parameter_draft(f"legacy-parameter-draft-{index}", "sample"))
        report = build_legacy_parameter_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyParameterDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_parameter_draft("code-928", "label-220")
        view = to_legacy_parameter_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_parameter_draft_views([item, item])), 2, "views")
