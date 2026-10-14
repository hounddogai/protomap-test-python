"""Capped notebook claims: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedNotebookClaimStatus(StrEnum):
    """Where a capped notebook claim is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedNotebookClaim:
    """A capped notebook claim. Its code is unique within a tenant."""

    code: str
    name: str
    schema_version: int
    starts_at: int
    version: int
    status: CappedNotebookClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedNotebookClaimStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedNotebookClaimStatus) -> bool:
        match self.status:
            case CappedNotebookClaimStatus.CREATED:
                match next_:
                    case CappedNotebookClaimStatus.VALIDATED | CappedNotebookClaimStatus.PUBLISHED:
                        return True
                return False
            case CappedNotebookClaimStatus.VALIDATED:
                return next_ == CappedNotebookClaimStatus.PUBLISHED
            case CappedNotebookClaimStatus.PUBLISHED:
                match next_:
                    case CappedNotebookClaimStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedNotebookClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped notebook claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'capped notebook claim'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.starts_at) + float(self.version), 2)

    def copy(self) -> CappedNotebookClaim:
        return CappedNotebookClaim(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            starts_at=self.starts_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_notebook_claim(code: str, name: str) -> CappedNotebookClaim:
    """Starts a capped notebook claim in status created."""
    return CappedNotebookClaim(
        code=code,
        name=name,
        schema_version=0,
        starts_at=0,
        version=0,
        status=CappedNotebookClaimStatus.CREATED,
    )


class CappedNotebookClaimRule(Protocol):
    """A rule a capped notebook claim must pass. Check returns its problems, or none."""

    def check(self, item: CappedNotebookClaim) -> list[str]: ...


@dataclass
class CappedNotebookClaimSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: CappedNotebookClaim) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class CappedNotebookClaimAllowedNameRule:
    allowed: list[str]

    def check(self, item: CappedNotebookClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class CappedNotebookClaimRequiredNameRule:
    message: str

    def check(self, item: CappedNotebookClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedNotebookClaimNameLengthRule:
    max_length: int

    def check(self, item: CappedNotebookClaim) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedNotebookClaimCodePrefixRule:
    prefix: str

    def check(self, item: CappedNotebookClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedNotebookClaimValidator:
    """Runs every rule of a capped notebook claim."""

    rules: list[CappedNotebookClaimRule]

    def validate(self, item: CappedNotebookClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedNotebookClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedNotebookClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_notebook_claim_validator() -> CappedNotebookClaimValidator:
    return CappedNotebookClaimValidator(
        rules=[CappedNotebookClaimSchemaVersionRangeRule(min=80, max=1000), CappedNotebookClaimAllowedNameRule(allowed=["default"]), CappedNotebookClaimRequiredNameRule(message="capped notebook claim needs a value"), CappedNotebookClaimNameLengthRule(max_length=255), CappedNotebookClaimCodePrefixRule(prefix="Q")],
    )


class CappedNotebookClaimStore(Protocol):
    """Keeps capped notebook claims by code."""

    def find(self, code: str) -> CappedNotebookClaim | None: ...

    def save(self, item: CappedNotebookClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedNotebookClaim]: ...


@dataclass
class MemoryCappedNotebookClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedNotebookClaim]
    order: list[str]

    def find(self, code: str) -> CappedNotebookClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedNotebookClaim) -> None:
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

    def list(self) -> list[CappedNotebookClaim]:
        out: list[CappedNotebookClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_notebook_claim_store() -> CappedNotebookClaimStore:
    return MemoryCappedNotebookClaimStore(items={}, order=[])


@dataclass
class CachedCappedNotebookClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedNotebookClaimStore
    entries: dict[str, CappedNotebookClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedNotebookClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedNotebookClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedNotebookClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedNotebookClaim]:
        return self.inner.list()


def new_cached_capped_notebook_claim_store(
    inner: MemoryCappedNotebookClaimStore,
    ttl: int,
    clock: Clock,
) -> CappedNotebookClaimStore:
    return CachedCappedNotebookClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedNotebookClaimQuery:
    """Selects capped notebook claims. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedNotebookClaim) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedNotebookClaim]) -> list[CappedNotebookClaim]:
        matched: list[CappedNotebookClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_notebook_claims(
    store: CappedNotebookClaimStore,
    query: CappedNotebookClaimQuery,
) -> list[CappedNotebookClaim]:
    return query.apply(store.list())


@dataclass
class CappedNotebookClaimView:
    """How screens and exports show a capped notebook claim."""

    code: str
    name: str
    schema_version_text: str
    starts_at: str
    version: str
    status_label: str


def to_capped_notebook_claim_view(item: CappedNotebookClaim) -> CappedNotebookClaimView:
    return CappedNotebookClaimView(
        code=item.code,
        name=truncate(item.name, 80),
        schema_version_text=str(item.schema_version),
        starts_at=str(item.starts_at),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_capped_notebook_claim_views(items: list[CappedNotebookClaim]) -> list[CappedNotebookClaimView]:
    views: list[CappedNotebookClaimView] = []
    for item in items:
        views.append(to_capped_notebook_claim_view(item))
    return views


def sum_capped_notebook_claim_view(view: CappedNotebookClaimView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_starts_at = int(view.starts_at)
    parsed_version = int(view.version)
    return float(parsed_schema_version) + float(parsed_starts_at) + float(parsed_version)


@dataclass
class CappedNotebookClaimReport:
    """Totals of capped notebook claims by name."""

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


def build_capped_notebook_claim_report(
    title: str,
    items: list[CappedNotebookClaim],
    clock: Clock,
) -> CappedNotebookClaimReport:
    groups: dict[str, list[CappedNotebookClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedNotebookClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return CappedNotebookClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedNotebookClaimManager:
    """Moves capped notebook claims through their life cycle and keeps a journal of what it did."""

    store: CappedNotebookClaimStore
    validator: CappedNotebookClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped notebook claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedNotebookClaimStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped notebook claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedNotebookClaimStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_notebook_claim_manager(store: CappedNotebookClaimStore, clock: Clock) -> CappedNotebookClaimManager:
    return CappedNotebookClaimManager(
        store=store,
        validator=default_capped_notebook_claim_validator(),
        clock=clock,
        journal=[],
    )


def capped_notebook_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20366.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20366.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_capped_notebook_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-notebook-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_capped_notebook_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_capped_notebook_claim_code(code: str) -> str:
    """Puts a capped notebook claim code in its canonical CNC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CNC-"):
        return clean
    return f"CNC-{clean.replace(' ', '-')}"
