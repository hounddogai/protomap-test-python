"""Guardrail scores: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.digest.analysis_target import AnalysisTarget
from acme_data.domains.experimentation.analysis.digest.analysis_tier import analysis_tier_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class GuardrailScoreStatus(StrEnum):
    """Where a guardrail score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GuardrailScore:
    """A guardrail score. Its code is unique within a tenant."""

    code: str
    name: str
    region: str
    owner_team: str
    notes: str
    margin: float
    external_ref: str
    status: GuardrailScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GuardrailScoreStatus) -> bool:
        match self.status:
            case GuardrailScoreStatus.NEW:
                return next_ == GuardrailScoreStatus.FAILED
            case GuardrailScoreStatus.QUEUED:
                return next_ == GuardrailScoreStatus.RUNNING
            case GuardrailScoreStatus.RUNNING:
                return next_ == GuardrailScoreStatus.FAILED
            case GuardrailScoreStatus.DONE:
                match next_:
                    case GuardrailScoreStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'guardrail score'} {self.code}"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> GuardrailScore:
        return GuardrailScore(
            code=self.code,
            name=self.name,
            region=self.region,
            owner_team=self.owner_team,
            notes=self.notes,
            margin=self.margin,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_guardrail_score(code: str, name: str) -> GuardrailScore:
    """Starts a guardrail score in status new."""
    return GuardrailScore(
        code=code,
        name=name,
        region="",
        owner_team="",
        notes="",
        margin=0.0,
        external_ref="",
        status=GuardrailScoreStatus.NEW,
    )


class GuardrailScoreRule(Protocol):
    """A rule a guardrail score must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailScore) -> list[str]: ...


@dataclass
class GuardrailScoreRequiredRegionRule:
    message: str

    def check(self, item: GuardrailScore) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailScoreMarginRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailScore) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class GuardrailScoreAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: GuardrailScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is duplicated"]
        return []


@dataclass
class GuardrailScoreValidator:
    """Runs every rule of a guardrail score."""

    rules: list[GuardrailScoreRule]

    def validate(self, item: GuardrailScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_score_validator() -> GuardrailScoreValidator:
    return GuardrailScoreValidator(
        rules=[GuardrailScoreRequiredRegionRule(message="guardrail score needs a value"), GuardrailScoreMarginRangeRule(min=4.7, max=504.4), GuardrailScoreAllowedOwnerTeamRule(allowed=["seasonal"])],
    )


class GuardrailScoreStore(Protocol):
    """Keeps guardrail scores by code."""

    def find(self, code: str) -> GuardrailScore | None: ...

    def save(self, item: GuardrailScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailScore]: ...


@dataclass
class MemoryGuardrailScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailScore]
    order: list[str]

    def find(self, code: str) -> GuardrailScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailScore) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[GuardrailScore]:
        out: list[GuardrailScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_score_store() -> GuardrailScoreStore:
    return MemoryGuardrailScoreStore(items={}, order=[])


@dataclass
class CachedGuardrailScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailScoreStore
    entries: dict[str, GuardrailScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailScore]:
        return self.inner.list()


def new_cached_guardrail_score_store(
    inner: MemoryGuardrailScoreStore,
    ttl: int,
    clock: Clock,
) -> GuardrailScoreStore:
    return CachedGuardrailScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailScoreQuery:
    """Selects guardrail scores. Empty fields match all."""

    region: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailScore) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailScore]) -> list[GuardrailScore]:
        matched: list[GuardrailScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_scores(store: GuardrailScoreStore, query: GuardrailScoreQuery) -> list[GuardrailScore]:
    return query.apply(store.list())


@dataclass
class GuardrailScoreView:
    """How screens and exports show a guardrail score."""

    code: str
    name: str
    region: str
    owner_team: str
    notes: str
    margin: str
    external_ref: str
    status_label: str


def to_guardrail_score_view(item: GuardrailScore) -> GuardrailScoreView:
    return GuardrailScoreView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 64),
        region=item.region,
        owner_team=truncate(item.owner_team, 120),
        notes=item.notes,
        margin=format(item.margin, ".2f"),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_score_views(items: list[GuardrailScore]) -> list[GuardrailScoreView]:
    views: list[GuardrailScoreView] = []
    for item in items:
        views.append(to_guardrail_score_view(item))
    return views


def sum_guardrail_score_view(view: GuardrailScoreView) -> float:
    parsed_margin = float(view.margin)
    return parsed_margin


@dataclass
class GuardrailScoreCoordinator:
    """Moves guardrail scores through their life cycle and keeps a journal of what it did."""

    store: GuardrailScoreStore
    validator: GuardrailScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail score {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailScoreStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailScoreStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_guardrail_score_coordinator(store: GuardrailScoreStore, clock: Clock) -> GuardrailScoreCoordinator:
    return GuardrailScoreCoordinator(
        store=store,
        validator=default_guardrail_score_validator(),
        clock=clock,
        journal=[],
    )


def normalize_guardrail_score_code(code: str) -> str:
    """Puts a guardrail score code in its canonical GS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GS-"):
        return clean
    return f"GS-{clean.replace(' ', '-')}"


def guardrail_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_analysis_targets_for_score(items: list[AnalysisTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_guardrail_scores_from_target(items: list[AnalysisTarget]) -> list[GuardrailScore]:
    out: list[GuardrailScore] = []
    for item in items:
        derived = new_guardrail_score(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_guardrail_score(item: GuardrailScore) -> float:
    return analysis_tier_weight(7, True)
