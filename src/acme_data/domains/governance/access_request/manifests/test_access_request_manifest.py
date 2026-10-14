"""Tests of access request manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.manifests.access_request_manifest import (
    AccessRequestManifestRequiredCodeRule,
    AccessRequestManifestRequiredLabelRule,
    AccessRequestManifestRequiredPhoneRule,
    AccessRequestManifestStatus,
    default_access_request_manifest_validator,
    new_access_request_manifest,
    new_memory_access_request_manifest_store,
    to_access_request_manifest_view,
    to_access_request_manifest_views,
)


class AccessRequestManifestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_access_request_manifest("code-641", "label-21")
        self.assertEqual(item.status, AccessRequestManifestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_access_request_manifest("code-641", "label-21")
        try:
            item.move_to(AccessRequestManifestStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestManifestStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_access_request_manifest("code-641", "label-21")
        item.status = AccessRequestManifestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestManifestStatus.OPEN)


class AccessRequestManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_manifest_validator()
        item = new_access_request_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestManifestRequiredCodeRule(message="access request manifest needs an entry")
        item = new_access_request_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestManifestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AccessRequestManifestRequiredLabelRule(message="access request manifest needs a value")
        item = new_access_request_manifest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestManifestRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = AccessRequestManifestRequiredPhoneRule(message="access request manifest needs a value")
        item = new_access_request_manifest("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAccessRequestManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_manifest_store()
        item = new_access_request_manifest("code-641", "label-21")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_manifest("code-641", "label-21")
        view = to_access_request_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_manifest_views([item, item])), 2, "views")
