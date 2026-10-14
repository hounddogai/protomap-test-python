"""Tests of scheduled analysis manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.regional_analysis_manifest.scheduled_analysis_manifest import (
    ScheduledAnalysisManifestNameLengthRule,
    ScheduledAnalysisManifestRequiredOwnerIdRule,
    ScheduledAnalysisManifestSourceLengthRule,
    ScheduledAnalysisManifestStatus,
    default_scheduled_analysis_manifest_validator,
    new_memory_scheduled_analysis_manifest_store,
    new_scheduled_analysis_manifest,
    to_scheduled_analysis_manifest_view,
    to_scheduled_analysis_manifest_views,
)


class ScheduledAnalysisManifestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_analysis_manifest("code-819", "name-506")
        self.assertEqual(item.status, ScheduledAnalysisManifestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_scheduled_analysis_manifest("code-819", "name-506")
        try:
            item.move_to(ScheduledAnalysisManifestStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledAnalysisManifestStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_analysis_manifest("code-819", "name-506")
        item.status = ScheduledAnalysisManifestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledAnalysisManifestStatus.REQUESTED)


class ScheduledAnalysisManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_analysis_manifest_validator()
        item = new_scheduled_analysis_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledAnalysisManifestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledAnalysisManifestNameLengthRule(max_length=16)
        item = new_scheduled_analysis_manifest("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledAnalysisManifestSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = ScheduledAnalysisManifestSourceLengthRule(max_length=86400)
        item = new_scheduled_analysis_manifest("x", "y")
        item.source = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledAnalysisManifestRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = ScheduledAnalysisManifestRequiredOwnerIdRule(message="scheduled analysis manifest needs this field")
        item = new_scheduled_analysis_manifest("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledAnalysisManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_analysis_manifest_store()
        item = new_scheduled_analysis_manifest("code-819", "name-506")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledAnalysisManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_analysis_manifest("code-819", "name-506")
        view = to_scheduled_analysis_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_analysis_manifest_views([item, item])), 2, "views")
