"""Masking rule overrides: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MaskingRuleOverrideStatus(StrEnum):
    """Where a masking rule override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MaskingRuleOverride:
    """The record of a masking rule override and its current status."""

    code: str
    title: str
    cost: float
    sequence: int
    checksum: str
    status: MaskingRuleOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleOverrideStatus) -> bool:
        match self.status:
            case MaskingRuleOverrideStatus.PROPOSED:
                return next_ == MaskingRuleOverrideStatus.WITHDRAWN
            case MaskingRuleOverrideStatus.APPROVED:
                match next_:
                    case MaskingRuleOverrideStatus.REJECTED | MaskingRuleOverrideStatus.WITHDRAWN:
                        return True
                return False
            case MaskingRuleOverrideStatus.REJECTED:
                match next_:
                    case MaskingRuleOverrideStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(self.cost - float(self.sequence), 2)

    def copy(self) -> MaskingRuleOverride:
        return MaskingRuleOverride(
            code=self.code,
            title=self.title,
            cost=self.cost,
            sequence=self.sequence,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_masking_rule_override(code: str, title: str) -> MaskingRuleOverride:
    """Starts a masking rule override in status proposed."""
    return MaskingRuleOverride(
        code=code,
        title=title,
        cost=0.0,
        sequence=0,
        checksum="",
        status=MaskingRuleOverrideStatus.PROPOSED,
    )


class MaskingRuleOverrideRule(Protocol):
    """A rule a masking rule override must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleOverride) -> list[str]: ...


@dataclass
class MaskingRuleOverrideAllowedCodeRule:
    allowed: list[str]

    def check(self, item: MaskingRuleOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class MaskingRuleOverrideSequenceRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleOverride) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class MaskingRuleOverrideCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRuleOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRuleOverrideRequiredCodeRule:
    message: str

    def check(self, item: MaskingRuleOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleOverrideRequiredTitleRule:
    message: str

    def check(self, item: MaskingRuleOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleOverrideValidator:
    """Runs every rule of a masking rule override."""

    rules: list[MaskingRuleOverrideRule]

    def validate(self, item: MaskingRuleOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_override_validator() -> MaskingRuleOverrideValidator:
    return MaskingRuleOverrideValidator(
        rules=[MaskingRuleOverrideAllowedCodeRule(allowed=[]), MaskingRuleOverrideSequenceRangeRule(min=120, max=120), MaskingRuleOverrideCodePrefixRule(prefix="X"), MaskingRuleOverrideRequiredCodeRule(message="masking rule override needs a value"), MaskingRuleOverrideRequiredTitleRule(message="masking rule override needs an entry")],
    )


class MaskingRuleOverrideStore(Protocol):
    """Keeps masking rule overrides by code."""

    def find(self, code: str) -> MaskingRuleOverride | None: ...

    def save(self, item: MaskingRuleOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleOverride]: ...


@dataclass
class MemoryMaskingRuleOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleOverride]
    order: list[str]

    def find(self, code: str) -> MaskingRuleOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleOverride) -> None:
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

    def list(self) -> list[MaskingRuleOverride]:
        out: list[MaskingRuleOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_override_store() -> MaskingRuleOverrideStore:
    return MemoryMaskingRuleOverrideStore(items={}, order=[])


@dataclass
class CachedMaskingRuleOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleOverrideStore
    entries: dict[str, MaskingRuleOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleOverride]:
        return self.inner.list()


def new_cached_masking_rule_override_store(
    inner: MemoryMaskingRuleOverrideStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleOverrideStore:
    return CachedMaskingRuleOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleOverrideQuery:
    """Selects masking rule overrides. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleOverride]) -> list[MaskingRuleOverride]:
        matched: list[MaskingRuleOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_overrides(
    store: MaskingRuleOverrideStore,
    query: MaskingRuleOverrideQuery,
) -> list[MaskingRuleOverride]:
    return query.apply(store.list())


@dataclass
class MaskingRuleOverrideView:
    """How screens and exports show a masking rule override."""

    code: str
    title: str
    cost_text: str
    sequence: str
    checksum: str
    status_label: str


def to_masking_rule_override_view(item: MaskingRuleOverride) -> MaskingRuleOverrideView:
    return MaskingRuleOverrideView(
        code=truncate(item.code, 80),
        title=item.title,
        cost_text=format(item.cost, ".2f"),
        sequence=str(item.sequence),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_override_views(items: list[MaskingRuleOverride]) -> list[MaskingRuleOverrideView]:
    views: list[MaskingRuleOverrideView] = []
    for item in items:
        views.append(to_masking_rule_override_view(item))
    return views


def sum_masking_rule_override_view(view: MaskingRuleOverrideView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_sequence = int(view.sequence)
    return parsed_cost + float(parsed_sequence)


@dataclass
class MaskingRuleOverrideReport:
    """Totals of masking rule overrides by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_masking_rule_override_report(
    title: str,
    items: list[MaskingRuleOverride],
    clock: Clock,
) -> MaskingRuleOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return MaskingRuleOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MaskingRuleOverrideWorkflow:
    """Moves masking rule overrides through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleOverrideStore
    validator: MaskingRuleOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule override {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleOverrideStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleOverrideStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_masking_rule_override_workflow(
    store: MaskingRuleOverrideStore,
    clock: Clock,
) -> MaskingRuleOverrideWorkflow:
    return MaskingRuleOverrideWorkflow(
        store=store,
        validator=default_masking_rule_override_validator(),
        clock=clock,
        journal=[],
    )


def masking_rule_override_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def masking_rule_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
