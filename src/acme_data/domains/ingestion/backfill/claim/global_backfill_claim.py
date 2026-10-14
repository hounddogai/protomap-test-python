"""Global backfill claims: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.manifests.backfill_draft import classify_backfill_draft
from acme_data.domains.ingestion.backfill.manifests.backfill_template import BackfillTemplate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalBackfillClaimStatus(StrEnum):
    """Where a global backfill claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalBackfillClaim:
    """A global backfill claim. Its code is unique within a tenant."""

    code: str
    title: str
    weight: float
    region: str
    created_at: int
    timezone: str
    dataset_id: str
    drift: float
    feature_name: str
    ends_at: int
    status: GlobalBackfillClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalBackfillClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalBackfillClaimStatus) -> bool:
        match self.status:
            case GlobalBackfillClaimStatus.IDLE:
                match next_:
                    case GlobalBackfillClaimStatus.WARMING:
                        return True
                return False
            case GlobalBackfillClaimStatus.WARMING:
                match next_:
                    case GlobalBackfillClaimStatus.STOPPED:
                        return True
                return False
            case GlobalBackfillClaimStatus.READY:
                return next_ == GlobalBackfillClaimStatus.STOPPED
            case GlobalBackfillClaimStatus.DRAINING:
                match next_:
                    case GlobalBackfillClaimStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalBackfillClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global backfill claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'global backfill claim'} {self.code}"

    def net_load(self) -> float:
        return round(self.drift + float(self.ends_at), 2)

    def copy(self) -> GlobalBackfillClaim:
        return GlobalBackfillClaim(
            code=self.code,
            title=self.title,
            weight=self.weight,
            region=self.region,
            created_at=self.created_at,
            timezone=self.timezone,
            dataset_id=self.dataset_id,
            drift=self.drift,
            feature_name=self.feature_name,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_backfill_claim(code: str, title: str) -> GlobalBackfillClaim:
    """Starts a global backfill claim in status idle."""
    return GlobalBackfillClaim(
        code=code,
        title=title,
        weight=0.0,
        region="",
        created_at=0,
        timezone="",
        dataset_id="",
        drift=0.0,
        feature_name="",
        ends_at=0,
        status=GlobalBackfillClaimStatus.IDLE,
    )


class GlobalBackfillClaimRule(Protocol):
    """A rule a global backfill claim must pass. Check returns its problems, or none."""

    def check(self, item: GlobalBackfillClaim) -> list[str]: ...


@dataclass
class GlobalBackfillClaimTimezoneLengthRule:
    max_length: int

    def check(self, item: GlobalBackfillClaim) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalBackfillClaimCodePrefixRule:
    prefix: str

    def check(self, item: GlobalBackfillClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalBackfillClaimEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalBackfillClaim) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalBackfillClaimRequiredCodeRule:
    message: str

    def check(self, item: GlobalBackfillClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalBackfillClaimValidator:
    """Runs every rule of a global backfill claim."""

    rules: list[GlobalBackfillClaimRule]

    def validate(self, item: GlobalBackfillClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalBackfillClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalBackfillClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_backfill_claim_validator() -> GlobalBackfillClaimValidator:
    return GlobalBackfillClaimValidator(
        rules=[GlobalBackfillClaimTimezoneLengthRule(max_length=16), GlobalBackfillClaimCodePrefixRule(prefix="REF"), GlobalBackfillClaimEndsAtRangeRule(min=16, max=86400), GlobalBackfillClaimRequiredCodeRule(message="global backfill claim needs this field")],
    )


class GlobalBackfillClaimStore(Protocol):
    """Keeps global backfill claims by code."""

    def find(self, code: str) -> GlobalBackfillClaim | None: ...

    def save(self, item: GlobalBackfillClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalBackfillClaim]: ...


@dataclass
class MemoryGlobalBackfillClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalBackfillClaim]
    order: list[str]

    def find(self, code: str) -> GlobalBackfillClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalBackfillClaim) -> None:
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

    def list(self) -> list[GlobalBackfillClaim]:
        out: list[GlobalBackfillClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_backfill_claim_store() -> GlobalBackfillClaimStore:
    return MemoryGlobalBackfillClaimStore(items={}, order=[])


@dataclass
class CachedGlobalBackfillClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalBackfillClaimStore
    entries: dict[str, GlobalBackfillClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalBackfillClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalBackfillClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalBackfillClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalBackfillClaim]:
        return self.inner.list()


def new_cached_global_backfill_claim_store(
    inner: MemoryGlobalBackfillClaimStore,
    ttl: int,
    clock: Clock,
) -> GlobalBackfillClaimStore:
    return CachedGlobalBackfillClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalBackfillClaimQuery:
    """Selects global backfill claims. Empty fields match all."""

    region: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalBackfillClaim) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalBackfillClaim]) -> list[GlobalBackfillClaim]:
        matched: list[GlobalBackfillClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_backfill_claims(
    store: GlobalBackfillClaimStore,
    query: GlobalBackfillClaimQuery,
) -> list[GlobalBackfillClaim]:
    return query.apply(store.list())


@dataclass
class GlobalBackfillClaimView:
    """How screens and exports show a global backfill claim."""

    code_text: str
    title: str
    weight: str
    region_text: str
    created_at_text: str
    timezone: str
    dataset_id: str
    drift: str
    feature_name_text: str
    ends_at: str
    status_label: str


def to_global_backfill_claim_view(item: GlobalBackfillClaim) -> GlobalBackfillClaimView:
    return GlobalBackfillClaimView(
        code_text=item.code,
        title=truncate(item.title, 64),
        weight=format(item.weight, ".2f"),
        region_text=item.region,
        created_at_text=str(item.created_at),
        timezone=item.timezone,
        dataset_id=truncate(item.dataset_id, 40),
        drift=format(item.drift, ".2f"),
        feature_name_text=item.feature_name,
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_global_backfill_claim_views(items: list[GlobalBackfillClaim]) -> list[GlobalBackfillClaimView]:
    views: list[GlobalBackfillClaimView] = []
    for item in items:
        views.append(to_global_backfill_claim_view(item))
    return views


def sum_global_backfill_claim_view(view: GlobalBackfillClaimView) -> float:
    parsed_weight = float(view.weight)
    parsed_created_at = int(view.created_at_text)
    parsed_drift = float(view.drift)
    return parsed_weight + float(parsed_created_at) + parsed_drift


@dataclass
class GlobalBackfillClaimReport:
    """Totals of global backfill claims by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_global_backfill_claim_report(
    title: str,
    items: list[GlobalBackfillClaim],
    clock: Clock,
) -> GlobalBackfillClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return GlobalBackfillClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalBackfillClaimWorkflow:
    """Moves global backfill claims through their life cycle and keeps a journal of what it did."""

    store: GlobalBackfillClaimStore
    validator: GlobalBackfillClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global backfill claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalBackfillClaimStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global backfill claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalBackfillClaimStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_backfill_claim_workflow(
    store: GlobalBackfillClaimStore,
    clock: Clock,
) -> GlobalBackfillClaimWorkflow:
    return GlobalBackfillClaimWorkflow(
        store=store,
        validator=default_global_backfill_claim_validator(),
        clock=clock,
        journal=[],
    )


def classify_global_backfill_claim(score: float) -> str:
    """Names the band a global backfill claim score falls in."""
    if score < 19.7:
        return "minimal"
    if score < 45.1:
        return "ok"
    if score < 67.7:
        return "critical"
    if score < 80.0:
        return "high"
    return "low"


def global_backfill_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_backfill_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19245.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19245.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_global_backfill_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-backfill-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_backfill_templates_for_claim(items: list[BackfillTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_global_backfill_claims_from_template(items: list[BackfillTemplate]) -> list[GlobalBackfillClaim]:
    out: list[GlobalBackfillClaim] = []
    for item in items:
        derived = new_global_backfill_claim(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_global_backfill_claim(item: GlobalBackfillClaim) -> str:
    return classify_backfill_draft(item.net_load())
