"""Lenient rollback rules: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientRollbackRuleStatus(StrEnum):
    """Where a lenient rollback rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientRollbackRule:
    """A lenient rollback rule as the rollback team keeps it."""

    code: str
    name: str
    tags: list[str]
    bytes_scanned: int
    dataset_id: str
    checksum: str
    status: LenientRollbackRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRollbackRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientRollbackRuleStatus) -> bool:
        match self.status:
            case LenientRollbackRuleStatus.PROPOSED:
                return next_ == LenientRollbackRuleStatus.REJECTED
            case LenientRollbackRuleStatus.APPROVED:
                return next_ == LenientRollbackRuleStatus.REJECTED or next_ == LenientRollbackRuleStatus.WITHDRAWN
            case LenientRollbackRuleStatus.REJECTED:
                return next_ == LenientRollbackRuleStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientRollbackRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient rollback rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> LenientRollbackRule:
        return LenientRollbackRule(
            code=self.code,
            name=self.name,
            tags=self.tags,
            bytes_scanned=self.bytes_scanned,
            dataset_id=self.dataset_id,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_rollback_rule(code: str, name: str) -> LenientRollbackRule:
    """Starts a lenient rollback rule in status proposed."""
    return LenientRollbackRule(
        code=code,
        name=name,
        tags=[],
        bytes_scanned=0,
        dataset_id="",
        checksum="",
        status=LenientRollbackRuleStatus.PROPOSED,
    )


class LenientRollbackRuleRule(Protocol):
    """A rule a lenient rollback rule must pass. Check returns its problems, or none."""

    def check(self, item: LenientRollbackRule) -> list[str]: ...


@dataclass
class LenientRollbackRuleTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: LenientRollbackRule) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class LenientRollbackRuleCodePrefixRule:
    prefix: str

    def check(self, item: LenientRollbackRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientRollbackRuleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientRollbackRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class LenientRollbackRuleValidator:
    """Runs every rule of a lenient rollback rule."""

    rules: list[LenientRollbackRuleRule]

    def validate(self, item: LenientRollbackRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRollbackRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRollbackRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_rollback_rule_validator() -> LenientRollbackRuleValidator:
    return LenientRollbackRuleValidator(
        rules=[LenientRollbackRuleTagsLimitRule(max_count=86400, banned=["pending", "batched", "batched"]), LenientRollbackRuleCodePrefixRule(prefix="REF"), LenientRollbackRuleAllowedCodeRule(allowed=["regional"])],
    )


class LenientRollbackRuleStore(Protocol):
    """Keeps lenient rollback rules by code."""

    def find(self, code: str) -> LenientRollbackRule | None: ...

    def save(self, item: LenientRollbackRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientRollbackRule]: ...


@dataclass
class MemoryLenientRollbackRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientRollbackRule]
    order: list[str]

    def find(self, code: str) -> LenientRollbackRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientRollbackRule) -> None:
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

    def list(self) -> list[LenientRollbackRule]:
        out: list[LenientRollbackRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_rollback_rule_store() -> LenientRollbackRuleStore:
    return MemoryLenientRollbackRuleStore(items={}, order=[])


@dataclass
class CachedLenientRollbackRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientRollbackRuleStore
    entries: dict[str, LenientRollbackRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientRollbackRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientRollbackRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientRollbackRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientRollbackRule]:
        return self.inner.list()


def new_cached_lenient_rollback_rule_store(
    inner: MemoryLenientRollbackRuleStore,
    ttl: int,
    clock: Clock,
) -> LenientRollbackRuleStore:
    return CachedLenientRollbackRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientRollbackRuleQuery:
    """Selects lenient rollback rules. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientRollbackRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientRollbackRule]) -> list[LenientRollbackRule]:
        matched: list[LenientRollbackRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_rollback_rules(
    store: LenientRollbackRuleStore,
    query: LenientRollbackRuleQuery,
) -> list[LenientRollbackRule]:
    return query.apply(store.list())


@dataclass
class LenientRollbackRuleView:
    """How screens and exports show a lenient rollback rule."""

    code_text: str
    name_text: str
    bytes_scanned: str
    dataset_id: str
    checksum_text: str
    status_label: str


def to_lenient_rollback_rule_view(item: LenientRollbackRule) -> LenientRollbackRuleView:
    return LenientRollbackRuleView(
        code_text=item.code,
        name_text=item.name,
        bytes_scanned=str(item.bytes_scanned),
        dataset_id=item.dataset_id,
        checksum_text=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_rollback_rule_views(items: list[LenientRollbackRule]) -> list[LenientRollbackRuleView]:
    views: list[LenientRollbackRuleView] = []
    for item in items:
        views.append(to_lenient_rollback_rule_view(item))
    return views


def sum_lenient_rollback_rule_view(view: LenientRollbackRuleView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_bytes_scanned)


@dataclass
class LenientRollbackRuleReport:
    """Totals of lenient rollback rules by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_lenient_rollback_rule_report(
    title: str,
    items: list[LenientRollbackRule],
    clock: Clock,
) -> LenientRollbackRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientRollbackRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientRollbackRuleDesk:
    """Moves lenient rollback rules through their life cycle and keeps a journal of what it did."""

    store: LenientRollbackRuleStore
    validator: LenientRollbackRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient rollback rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientRollbackRuleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient rollback rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientRollbackRuleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_lenient_rollback_rule_desk(store: LenientRollbackRuleStore, clock: Clock) -> LenientRollbackRuleDesk:
    return LenientRollbackRuleDesk(
        store=store,
        validator=default_lenient_rollback_rule_validator(),
        clock=clock,
        journal=[],
    )


def lenient_rollback_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86636.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86636.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_lenient_rollback_rule_code(code: str) -> str:
    """Puts a lenient rollback rule code in its canonical LRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LRR-"):
        return clean
    return f"LRR-{clean.replace(' ', '-')}"
