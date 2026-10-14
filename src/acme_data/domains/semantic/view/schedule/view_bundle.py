"""View bundles: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.profile.batched_join_path_window import (
    BatchedJoinPathWindow,
    batched_join_path_window_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ViewBundleStatus(StrEnum):
    """Where a view bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ViewBundle:
    """One view bundle, with what the planners need to act on it."""

    code: str
    name: str
    row_count: int
    timezone: str
    ends_at: int
    title: str
    threshold: float
    status: ViewBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ViewBundleStatus) -> bool:
        match self.status:
            case ViewBundleStatus.REQUESTED:
                return next_ == ViewBundleStatus.EXPIRED
            case ViewBundleStatus.GRANTED:
                match next_:
                    case ViewBundleStatus.EXPIRED:
                        return True
                return False
            case ViewBundleStatus.REVOKED:
                return next_ == ViewBundleStatus.EXPIRED
        return False

    def move_to(self, next_: ViewBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_value(self) -> float:
        return round(float(self.row_count) - self.threshold, 2)

    def copy(self) -> ViewBundle:
        return ViewBundle(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            timezone=self.timezone,
            ends_at=self.ends_at,
            title=self.title,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_view_bundle(code: str, name: str) -> ViewBundle:
    """Starts a view bundle in status requested."""
    return ViewBundle(
        code=code,
        name=name,
        row_count=0,
        timezone="",
        ends_at=0,
        title="",
        threshold=0.0,
        status=ViewBundleStatus.REQUESTED,
    )


class ViewBundleRule(Protocol):
    """A rule a view bundle must pass. Check returns its problems, or none."""

    def check(self, item: ViewBundle) -> list[str]: ...


@dataclass
class ViewBundleRequiredTitleRule:
    message: str

    def check(self, item: ViewBundle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewBundleTitleLengthRule:
    max_length: int

    def check(self, item: ViewBundle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewBundleAllowedNameRule:
    allowed: list[str]

    def check(self, item: ViewBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class ViewBundleRequiredNameRule:
    message: str

    def check(self, item: ViewBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewBundleNameLengthRule:
    max_length: int

    def check(self, item: ViewBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewBundleCodePrefixRule:
    prefix: str

    def check(self, item: ViewBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ViewBundleValidator:
    """Runs every rule of a view bundle."""

    rules: list[ViewBundleRule]

    def validate(self, item: ViewBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ViewBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_bundle_validator() -> ViewBundleValidator:
    return ViewBundleValidator(
        rules=[ViewBundleRequiredTitleRule(message="view bundle needs this field"), ViewBundleTitleLengthRule(max_length=3600), ViewBundleAllowedNameRule(allowed=["strict", "fallback"]), ViewBundleRequiredNameRule(message="view bundle needs this field"), ViewBundleNameLengthRule(max_length=120), ViewBundleCodePrefixRule(prefix="OPS")],
    )


def probe_view_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_view_bundle(score: float) -> str:
    """Names the band a view bundle score falls in."""
    if score < 9.2:
        return "minimal"
    if score < 11.7:
        return "watch"
    if score < 24.7:
        return "ok"
    if score < 74.0:
        return "high"
    return "critical"


def merge_view_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_batched_join_path_windows_for_bundle(items: list[BatchedJoinPathWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_view_bundles_from_window(items: list[BatchedJoinPathWindow]) -> list[ViewBundle]:
    out: list[ViewBundle] = []
    for item in items:
        derived = new_view_bundle(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_view_bundle(item: ViewBundle) -> str:
    return batched_join_path_window_bucket(item.projected_value())
