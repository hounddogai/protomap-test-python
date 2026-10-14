"""Idle cluster agreements: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterAgreementStatus(StrEnum):
    """Where a idle cluster agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class IdleClusterAgreement:
    """One idle cluster agreement, with what the planners need to act on it."""

    code: str
    label: str
    ratio: float
    owner_id: str
    description: str
    summary: str
    limit: int
    pinned: bool
    status: IdleClusterAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterAgreementStatus) -> bool:
        match self.status:
            case IdleClusterAgreementStatus.IDLE:
                return next_ == IdleClusterAgreementStatus.WARMING or next_ == IdleClusterAgreementStatus.DRAINING
            case IdleClusterAgreementStatus.WARMING:
                match next_:
                    case IdleClusterAgreementStatus.STOPPED:
                        return True
                return False
            case IdleClusterAgreementStatus.READY:
                return next_ == IdleClusterAgreementStatus.DRAINING or next_ == IdleClusterAgreementStatus.STOPPED
            case IdleClusterAgreementStatus.DRAINING:
                return next_ == IdleClusterAgreementStatus.STOPPED
        return False

    def move_to(self, next_: IdleClusterAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_value(self) -> float:
        return round(float(self.limit) + self.ratio, 2)

    def copy(self) -> IdleClusterAgreement:
        return IdleClusterAgreement(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            owner_id=self.owner_id,
            description=self.description,
            summary=self.summary,
            limit=self.limit,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_idle_cluster_agreement(code: str, label: str) -> IdleClusterAgreement:
    """Starts a idle cluster agreement in status idle."""
    return IdleClusterAgreement(
        code=code,
        label=label,
        ratio=0.0,
        owner_id="",
        description="",
        summary="",
        limit=0,
        pinned=False,
        status=IdleClusterAgreementStatus.IDLE,
    )


class IdleClusterAgreementRule(Protocol):
    """A rule a idle cluster agreement must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterAgreement) -> list[str]: ...


@dataclass
class IdleClusterAgreementRequiredLabelRule:
    message: str

    def check(self, item: IdleClusterAgreement) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterAgreementCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterAgreementRequiredOwnerIdRule:
    message: str

    def check(self, item: IdleClusterAgreement) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterAgreementValidator:
    """Runs every rule of a idle cluster agreement."""

    rules: list[IdleClusterAgreementRule]

    def validate(self, item: IdleClusterAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_agreement_validator() -> IdleClusterAgreementValidator:
    return IdleClusterAgreementValidator(
        rules=[IdleClusterAgreementRequiredLabelRule(message="idle cluster agreement needs an entry"), IdleClusterAgreementCodeLengthRule(max_length=255), IdleClusterAgreementRequiredOwnerIdRule(message="idle cluster agreement needs an entry")],
    )


class IdleClusterAgreementStore(Protocol):
    """Keeps idle cluster agreements by code."""

    def find(self, code: str) -> IdleClusterAgreement | None: ...

    def save(self, item: IdleClusterAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterAgreement]: ...


@dataclass
class MemoryIdleClusterAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterAgreement]
    order: list[str]

    def find(self, code: str) -> IdleClusterAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterAgreement) -> None:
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

    def list(self) -> list[IdleClusterAgreement]:
        out: list[IdleClusterAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_agreement_store() -> IdleClusterAgreementStore:
    return MemoryIdleClusterAgreementStore(items={}, order=[])


@dataclass
class CachedIdleClusterAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterAgreementStore
    entries: dict[str, IdleClusterAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterAgreement]:
        return self.inner.list()


def new_cached_idle_cluster_agreement_store(
    inner: MemoryIdleClusterAgreementStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterAgreementStore:
    return CachedIdleClusterAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterAgreementQuery:
    """Selects idle cluster agreements. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterAgreement]) -> list[IdleClusterAgreement]:
        matched: list[IdleClusterAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_agreements(
    store: IdleClusterAgreementStore,
    query: IdleClusterAgreementQuery,
) -> list[IdleClusterAgreement]:
    return query.apply(store.list())


@dataclass
class IdleClusterAgreementView:
    """How screens and exports show a idle cluster agreement."""

    code: str
    label: str
    ratio: str
    owner_id: str
    description: str
    summary: str
    limit: str
    pinned: str
    status_label: str


def to_idle_cluster_agreement_view(item: IdleClusterAgreement) -> IdleClusterAgreementView:
    return IdleClusterAgreementView(
        code=item.code,
        label=truncate(item.label, 120),
        ratio=format(item.ratio, ".2f"),
        owner_id=item.owner_id,
        description=item.description,
        summary=truncate(item.summary, 40),
        limit=str(item.limit),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_agreement_views(items: list[IdleClusterAgreement]) -> list[IdleClusterAgreementView]:
    views: list[IdleClusterAgreementView] = []
    for item in items:
        views.append(to_idle_cluster_agreement_view(item))
    return views


def sum_idle_cluster_agreement_view(view: IdleClusterAgreementView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_limit = int(view.limit)
    return parsed_ratio + float(parsed_limit)


@dataclass
class IdleClusterAgreementReport:
    """Totals of idle cluster agreements by label."""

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


def build_idle_cluster_agreement_report(
    title: str,
    items: list[IdleClusterAgreement],
    clock: Clock,
) -> IdleClusterAgreementReport:
    groups: dict[str, list[IdleClusterAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return IdleClusterAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterAgreementService:
    """Moves idle cluster agreements through their life cycle and keeps a journal of what it did."""

    store: IdleClusterAgreementStore
    validator: IdleClusterAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterAgreementStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterAgreementStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_idle_cluster_agreement_service(
    store: IdleClusterAgreementStore,
    clock: Clock,
) -> IdleClusterAgreementService:
    return IdleClusterAgreementService(
        store=store,
        validator=default_idle_cluster_agreement_validator(),
        clock=clock,
        journal=[],
    )


def classify_idle_cluster_agreement(score: float) -> str:
    """Names the band a idle cluster agreement score falls in."""
    if score < 48.9:
        return "watch"
    if score < 64.6:
        return "low"
    return "medium"


def idle_cluster_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def idle_cluster_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3081.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3081.0:
            break
        spent += amount
        accepted += 1
    return accepted


def idle_cluster_agreement_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
