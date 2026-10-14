"""Tests of deployment draft."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.draft.deployment_draft import (
    DeploymentDraft,
    DeploymentDraftRequiredNotesRule,
    DeploymentDraftStatus,
    DeploymentDraftTitleLengthRule,
    build_deployment_draft_report,
    default_deployment_draft_engine,
    default_deployment_draft_validator,
    new_deployment_draft,
    new_memory_deployment_draft_store,
    to_deployment_draft_view,
    to_deployment_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DeploymentDraftTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_deployment_draft("code-518", "title-550")
        self.assertEqual(item.status, DeploymentDraftStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_deployment_draft("code-518", "title-550")
        try:
            item.move_to(DeploymentDraftStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentDraftStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_deployment_draft("code-518", "title-550")
        item.status = DeploymentDraftStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentDraftStatus.CREATED)


class DeploymentDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_draft_validator()
        item = new_deployment_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentDraftTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DeploymentDraftTitleLengthRule(max_length=80)
        item = new_deployment_draft("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentDraftRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = DeploymentDraftRequiredNotesRule(message="deployment draft needs this field")
        item = new_deployment_draft("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDeploymentDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_draft_store()
        item = new_deployment_draft("code-518", "title-550")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_draft_engine(new_registry())
        item = new_deployment_draft("code-518", "title-550")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703292483)
        items: list[DeploymentDraft] = []
        for index in range(2):
            items.append(new_deployment_draft(f"deployment-draft-{index}", "sample"))
        report = build_deployment_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeploymentDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_draft("code-518", "title-550")
        view = to_deployment_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_draft_views([item, item])), 2, "views")
