"""Fallback tag policy rollups: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.term_cycle.lenient_glossary_term_ledger import (
    LenientGlossaryTermLedger,
    normalize_lenient_glossary_term_ledger_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackTagPolicyRollupStatus(StrEnum):
    """Where a fallback tag policy rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackTagPolicyRollup:
    """One fallback tag policy rollup, with what the planners need to act on it."""

    code: str
    name: str
    drift: float
    ceiling: float
    visible: bool
    freshness_hours: int
    approved: bool
    segment: str
    label: str
    accuracy: float
    version: int
    status: FallbackTagPolicyRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackTagPolicyRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackTagPolicyRollupStatus) -> bool:
        match self.status:
            case FallbackTagPolicyRollupStatus.DRAFT:
                match next_:
                    case FallbackTagPolicyRollupStatus.PENDING:
                        return True
                return False
            case FallbackTagPolicyRollupStatus.PENDING:
                match next_:
                    case FallbackTagPolicyRollupStatus.SUSPENDED:
                        return True
                return False
            case FallbackTagPolicyRollupStatus.ACTIVE:
                match next_:
                    case FallbackTagPolicyRollupStatus.CLOSED:
                        return True
                return False
            case FallbackTagPolicyRollupStatus.SUSPENDED:
                match next_:
                    case FallbackTagPolicyRollupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackTagPolicyRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback tag policy rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_total(self) -> float:
        return round(float(self.freshness_hours) + self.accuracy, 2)

    def copy(self) -> FallbackTagPolicyRollup:
        return FallbackTagPolicyRollup(
            code=self.code,
            name=self.name,
            drift=self.drift,
            ceiling=self.ceiling,
            visible=self.visible,
            freshness_hours=self.freshness_hours,
            approved=self.approved,
            segment=self.segment,
            label=self.label,
            accuracy=self.accuracy,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_tag_policy_rollup(code: str, name: str) -> FallbackTagPolicyRollup:
    """Starts a fallback tag policy rollup in status draft."""
    return FallbackTagPolicyRollup(
        code=code,
        name=name,
        drift=0.0,
        ceiling=0.0,
        visible=False,
        freshness_hours=0,
        approved=False,
        segment="",
        label="",
        accuracy=0.0,
        version=0,
        status=FallbackTagPolicyRollupStatus.DRAFT,
    )


class FallbackTagPolicyRollupRule(Protocol):
    """A rule a fallback tag policy rollup must pass. Check returns its problems, or none."""

    def check(self, item: FallbackTagPolicyRollup) -> list[str]: ...


@dataclass
class FallbackTagPolicyRollupNameLengthRule:
    max_length: int

    def check(self, item: FallbackTagPolicyRollup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackTagPolicyRollupCodePrefixRule:
    prefix: str

    def check(self, item: FallbackTagPolicyRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackTagPolicyRollupRequiredNameRule:
    message: str

    def check(self, item: FallbackTagPolicyRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackTagPolicyRollupLabelLengthRule:
    max_length: int

    def check(self, item: FallbackTagPolicyRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackTagPolicyRollupValidator:
    """Runs every rule of a fallback tag policy rollup."""

    rules: list[FallbackTagPolicyRollupRule]

    def validate(self, item: FallbackTagPolicyRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackTagPolicyRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackTagPolicyRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_tag_policy_rollup_validator() -> FallbackTagPolicyRollupValidator:
    return FallbackTagPolicyRollupValidator(
        rules=[FallbackTagPolicyRollupNameLengthRule(max_length=64), FallbackTagPolicyRollupCodePrefixRule(prefix="Q"), FallbackTagPolicyRollupRequiredNameRule(message="fallback tag policy rollup needs a value"), FallbackTagPolicyRollupLabelLengthRule(max_length=1000)],
    )


class FallbackTagPolicyRollupStore(Protocol):
    """Keeps fallback tag policy rollups by code."""

    def find(self, code: str) -> FallbackTagPolicyRollup | None: ...

    def save(self, item: FallbackTagPolicyRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackTagPolicyRollup]: ...


@dataclass
class MemoryFallbackTagPolicyRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackTagPolicyRollup]
    order: list[str]

    def find(self, code: str) -> FallbackTagPolicyRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackTagPolicyRollup) -> None:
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

    def list(self) -> list[FallbackTagPolicyRollup]:
        out: list[FallbackTagPolicyRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_tag_policy_rollup_store() -> FallbackTagPolicyRollupStore:
    return MemoryFallbackTagPolicyRollupStore(items={}, order=[])


@dataclass
class CachedFallbackTagPolicyRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackTagPolicyRollupStore
    entries: dict[str, FallbackTagPolicyRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackTagPolicyRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackTagPolicyRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackTagPolicyRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackTagPolicyRollup]:
        return self.inner.list()


def new_cached_fallback_tag_policy_rollup_store(
    inner: MemoryFallbackTagPolicyRollupStore,
    ttl: int,
    clock: Clock,
) -> FallbackTagPolicyRollupStore:
    return CachedFallbackTagPolicyRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackTagPolicyRollupQuery:
    """Selects fallback tag policy rollups. Empty fields match all."""

    segment: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackTagPolicyRollup) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackTagPolicyRollup]) -> list[FallbackTagPolicyRollup]:
        matched: list[FallbackTagPolicyRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_tag_policy_rollups(
    store: FallbackTagPolicyRollupStore,
    query: FallbackTagPolicyRollupQuery,
) -> list[FallbackTagPolicyRollup]:
    return query.apply(store.list())


@dataclass
class FallbackTagPolicyRollupView:
    """How screens and exports show a fallback tag policy rollup."""

    code: str
    name: str
    drift: str
    ceiling_text: str
    visible: str
    freshness_hours: str
    approved: str
    segment: str
    label_text: str
    accuracy: str
    version_text: str
    status_label: str


def to_fallback_tag_policy_rollup_view(item: FallbackTagPolicyRollup) -> FallbackTagPolicyRollupView:
    return FallbackTagPolicyRollupView(
        code=item.code,
        name=item.name,
        drift=format(item.drift, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        visible=f"{item.visible}",
        freshness_hours=str(item.freshness_hours),
        approved=f"{item.approved}",
        segment=item.segment,
        label_text=item.label,
        accuracy=format(item.accuracy, ".2f"),
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_tag_policy_rollup_views(items: list[FallbackTagPolicyRollup]) -> list[FallbackTagPolicyRollupView]:
    views: list[FallbackTagPolicyRollupView] = []
    for item in items:
        views.append(to_fallback_tag_policy_rollup_view(item))
    return views


def sum_fallback_tag_policy_rollup_view(view: FallbackTagPolicyRollupView) -> float:
    parsed_drift = float(view.drift)
    parsed_ceiling = float(view.ceiling_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_drift + parsed_ceiling + float(parsed_freshness_hours)


@dataclass
class FallbackTagPolicyRollupReport:
    """Totals of fallback tag policy rollups by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_fallback_tag_policy_rollup_report(
    title: str,
    items: list[FallbackTagPolicyRollup],
    clock: Clock,
) -> FallbackTagPolicyRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackTagPolicyRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackTagPolicyRollupDesk:
    """Moves fallback tag policy rollups through their life cycle and keeps a journal of what it did."""

    store: FallbackTagPolicyRollupStore
    validator: FallbackTagPolicyRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback tag policy rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackTagPolicyRollupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback tag policy rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackTagPolicyRollupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_fallback_tag_policy_rollup_desk(
    store: FallbackTagPolicyRollupStore,
    clock: Clock,
) -> FallbackTagPolicyRollupDesk:
    return FallbackTagPolicyRollupDesk(
        store=store,
        validator=default_fallback_tag_policy_rollup_validator(),
        clock=clock,
        journal=[],
    )


def normalize_fallback_tag_policy_rollup_code(code: str) -> str:
    """Puts a fallback tag policy rollup code in its canonical FTPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FTPR-"):
        return clean
    return f"FTPR-{clean.replace(' ', '-')}"


def fallback_tag_policy_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def probe_fallback_tag_policy_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-tag-policy-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_lenient_glossary_term_ledgers_for_rollup(items: list[LenientGlossaryTermLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_fallback_tag_policy_rollups_from_ledger(
    items: list[LenientGlossaryTermLedger],
) -> list[FallbackTagPolicyRollup]:
    out: list[FallbackTagPolicyRollup] = []
    for item in items:
        derived = new_fallback_tag_policy_rollup(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def score_fallback_tag_policy_rollup(item: FallbackTagPolicyRollup) -> str:
    return normalize_lenient_glossary_term_ledger_code(item.code)
