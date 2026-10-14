"""Fallback replay overrides: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackReplayOverrideStatus(StrEnum):
    """Where a fallback replay override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackReplayOverride:
    """The record of a fallback replay override and its current status."""

    code: str
    label: str
    model_id: str
    archived: bool
    attributes: dict[str, str]
    row_count: int
    title: str
    feature_name: str
    tags: list[str]
    status: FallbackReplayOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackReplayOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackReplayOverrideStatus) -> bool:
        match self.status:
            case FallbackReplayOverrideStatus.REQUESTED:
                return next_ == FallbackReplayOverrideStatus.GRANTED or next_ == FallbackReplayOverrideStatus.EXPIRED
            case FallbackReplayOverrideStatus.GRANTED:
                return next_ == FallbackReplayOverrideStatus.REVOKED or next_ == FallbackReplayOverrideStatus.EXPIRED
            case FallbackReplayOverrideStatus.REVOKED:
                return next_ == FallbackReplayOverrideStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackReplayOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback replay override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback replay override'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> FallbackReplayOverride:
        return FallbackReplayOverride(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            archived=self.archived,
            attributes=self.attributes,
            row_count=self.row_count,
            title=self.title,
            feature_name=self.feature_name,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_replay_override(code: str, label: str) -> FallbackReplayOverride:
    """Starts a fallback replay override in status requested."""
    return FallbackReplayOverride(
        code=code,
        label=label,
        model_id="",
        archived=False,
        attributes={},
        row_count=0,
        title="",
        feature_name="",
        tags=[],
        status=FallbackReplayOverrideStatus.REQUESTED,
    )


class FallbackReplayOverrideRule(Protocol):
    """A rule a fallback replay override must pass. Check returns its problems, or none."""

    def check(self, item: FallbackReplayOverride) -> list[str]: ...


@dataclass
class FallbackReplayOverrideTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: FallbackReplayOverride) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class FallbackReplayOverrideAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: FallbackReplayOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is duplicated"]
        return []


@dataclass
class FallbackReplayOverrideArchivedGuardRule:
    limit: int

    def check(self, item: FallbackReplayOverride) -> list[str]:
        if item.archived and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while archived"]
        return []


@dataclass
class FallbackReplayOverrideValidator:
    """Runs every rule of a fallback replay override."""

    rules: list[FallbackReplayOverrideRule]

    def validate(self, item: FallbackReplayOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackReplayOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackReplayOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_replay_override_validator() -> FallbackReplayOverrideValidator:
    return FallbackReplayOverrideValidator(
        rules=[FallbackReplayOverrideTagsLimitRule(max_count=32, banned=["lenient"]), FallbackReplayOverrideAllowedModelIdRule(allowed=["primary"]), FallbackReplayOverrideArchivedGuardRule(limit=255)],
    )


@dataclass
class FallbackReplayOverrideReport:
    """Totals of fallback replay overrides by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_fallback_replay_override_report(
    title: str,
    items: list[FallbackReplayOverride],
    clock: Clock,
) -> FallbackReplayOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackReplayOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_fallback_replay_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_fallback_replay_override(score: float) -> str:
    """Names the band a fallback replay override score falls in."""
    if score < 4.2:
        return "elevated"
    if score < 64.6:
        return "high"
    if score < 75.3:
        return "medium"
    return "critical"


def probe_fallback_replay_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-replay-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
