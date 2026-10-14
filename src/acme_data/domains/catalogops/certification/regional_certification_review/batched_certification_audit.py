"""Batched certification audits: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedCertificationAuditStatus(StrEnum):
    """Where a batched certification audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedCertificationAudit:
    """A batched certification audit as the certification team keeps it."""

    code: str
    label: str
    owner_team: str
    starts_at: int
    watermark: int
    job_id: str
    status: BatchedCertificationAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCertificationAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedCertificationAuditStatus) -> bool:
        match self.status:
            case BatchedCertificationAuditStatus.CREATED:
                return next_ == BatchedCertificationAuditStatus.PUBLISHED or next_ == BatchedCertificationAuditStatus.RETIRED
            case BatchedCertificationAuditStatus.VALIDATED:
                return next_ == BatchedCertificationAuditStatus.PUBLISHED or next_ == BatchedCertificationAuditStatus.RETIRED
            case BatchedCertificationAuditStatus.PUBLISHED:
                match next_:
                    case BatchedCertificationAuditStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedCertificationAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched certification audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(float(self.watermark) * float(self.starts_at), 2)

    def copy(self) -> BatchedCertificationAudit:
        return BatchedCertificationAudit(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            starts_at=self.starts_at,
            watermark=self.watermark,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_certification_audit(code: str, label: str) -> BatchedCertificationAudit:
    """Starts a batched certification audit in status created."""
    return BatchedCertificationAudit(
        code=code,
        label=label,
        owner_team="",
        starts_at=0,
        watermark=0,
        job_id="",
        status=BatchedCertificationAuditStatus.CREATED,
    )


class BatchedCertificationAuditRule(Protocol):
    """A rule a batched certification audit must pass. Check returns its problems, or none."""

    def check(self, item: BatchedCertificationAudit) -> list[str]: ...


@dataclass
class BatchedCertificationAuditRequiredOwnerTeamRule:
    message: str

    def check(self, item: BatchedCertificationAudit) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCertificationAuditOwnerTeamLengthRule:
    max_length: int

    def check(self, item: BatchedCertificationAudit) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCertificationAuditCodePrefixRule:
    prefix: str

    def check(self, item: BatchedCertificationAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedCertificationAuditStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedCertificationAudit) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class BatchedCertificationAuditAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: BatchedCertificationAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is too long"]
        return []


@dataclass
class BatchedCertificationAuditCodeLengthRule:
    max_length: int

    def check(self, item: BatchedCertificationAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCertificationAuditValidator:
    """Runs every rule of a batched certification audit."""

    rules: list[BatchedCertificationAuditRule]

    def validate(self, item: BatchedCertificationAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedCertificationAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedCertificationAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_certification_audit_validator() -> BatchedCertificationAuditValidator:
    return BatchedCertificationAuditValidator(
        rules=[BatchedCertificationAuditRequiredOwnerTeamRule(message="batched certification audit needs a value"), BatchedCertificationAuditOwnerTeamLengthRule(max_length=32), BatchedCertificationAuditCodePrefixRule(prefix="OPS"), BatchedCertificationAuditStartsAtRangeRule(min=1000, max=3600), BatchedCertificationAuditAllowedOwnerTeamRule(allowed=["weighted", "manual", "fallback"]), BatchedCertificationAuditCodeLengthRule(max_length=32)],
    )


class BatchedCertificationAuditStore(Protocol):
    """Keeps batched certification audits by code."""

    def find(self, code: str) -> BatchedCertificationAudit | None: ...

    def save(self, item: BatchedCertificationAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedCertificationAudit]: ...


@dataclass
class MemoryBatchedCertificationAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedCertificationAudit]
    order: list[str]

    def find(self, code: str) -> BatchedCertificationAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedCertificationAudit) -> None:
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

    def list(self) -> list[BatchedCertificationAudit]:
        out: list[BatchedCertificationAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_certification_audit_store() -> BatchedCertificationAuditStore:
    return MemoryBatchedCertificationAuditStore(items={}, order=[])


@dataclass
class CachedBatchedCertificationAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedCertificationAuditStore
    entries: dict[str, BatchedCertificationAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedCertificationAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedCertificationAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedCertificationAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedCertificationAudit]:
        return self.inner.list()


def new_cached_batched_certification_audit_store(
    inner: MemoryBatchedCertificationAuditStore,
    ttl: int,
    clock: Clock,
) -> BatchedCertificationAuditStore:
    return CachedBatchedCertificationAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedCertificationAuditQuery:
    """Selects batched certification audits. Empty fields match all."""

    owner_team: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedCertificationAudit) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedCertificationAudit]) -> list[BatchedCertificationAudit]:
        matched: list[BatchedCertificationAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_certification_audits(
    store: BatchedCertificationAuditStore,
    query: BatchedCertificationAuditQuery,
) -> list[BatchedCertificationAudit]:
    return query.apply(store.list())


class BatchedCertificationAuditModifier(Protocol):
    """One step of the batched certification audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedCertificationAudit, value: float) -> float: ...


@dataclass
class OwnerTeamBatchedCertificationAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: BatchedCertificationAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumBatchedCertificationAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedCertificationAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedBatchedCertificationAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedCertificationAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedCertificationAuditEngine:
    """Runs the batched certification audit steps in order and keeps a trace of each."""

    steps: list[BatchedCertificationAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedCertificationAudit) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedCertificationAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_certification_audit_engine(flags: Registry) -> BatchedCertificationAuditEngine:
    return BatchedCertificationAuditEngine(
        steps=[OwnerTeamBatchedCertificationAuditAdjuster(factors={"south": 0.8, "central": 0.87, "retail": 1.25}), MinimumBatchedCertificationAuditAdjuster(minimum=43.2), FlaggedBatchedCertificationAuditAdjuster(flags=flags, flag="batched-certification-audit-default", percent=-2.2)],
        trace=[],
        floor=2.5,
        ceiling=18083.8,
    )


@dataclass
class BatchedCertificationAuditView:
    """How screens and exports show a batched certification audit."""

    code: str
    label_text: str
    owner_team: str
    starts_at_text: str
    watermark_text: str
    job_id_text: str
    status_label: str


def to_batched_certification_audit_view(item: BatchedCertificationAudit) -> BatchedCertificationAuditView:
    return BatchedCertificationAuditView(
        code=item.code,
        label_text=truncate(item.label, 40),
        owner_team=item.owner_team,
        starts_at_text=str(item.starts_at),
        watermark_text=str(item.watermark),
        job_id_text=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_batched_certification_audit_views(
    items: list[BatchedCertificationAudit],
) -> list[BatchedCertificationAuditView]:
    views: list[BatchedCertificationAuditView] = []
    for item in items:
        views.append(to_batched_certification_audit_view(item))
    return views


def sum_batched_certification_audit_view(view: BatchedCertificationAuditView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_starts_at) + float(parsed_watermark)


@dataclass
class BatchedCertificationAuditReport:
    """Totals of batched certification audits by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_batched_certification_audit_report(
    title: str,
    items: list[BatchedCertificationAudit],
    clock: Clock,
) -> BatchedCertificationAuditReport:
    groups: dict[str, list[BatchedCertificationAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedCertificationAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return BatchedCertificationAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedCertificationAuditDesk:
    """Moves batched certification audits through their life cycle and keeps a journal of what it did."""

    store: BatchedCertificationAuditStore
    validator: BatchedCertificationAuditValidator
    clock: Clock
    journal: list[str]
    engine: BatchedCertificationAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched certification audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedCertificationAuditStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched certification audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedCertificationAuditStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched certification audit {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_batched_certification_audit_desk(
    store: BatchedCertificationAuditStore,
    clock: Clock,
    flags: Registry,
) -> BatchedCertificationAuditDesk:
    return BatchedCertificationAuditDesk(
        store=store,
        validator=default_batched_certification_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_certification_audit_engine(flags),
    )


def classify_batched_certification_audit(score: float) -> str:
    """Names the band a batched certification audit score falls in."""
    if score < 3.0:
        return "medium"
    if score < 6.9:
        return "watch"
    return "low"


def probe_batched_certification_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-certification-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_certification_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97182.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97182.0:
            break
        spent += amount
        accepted += 1
    return accepted
