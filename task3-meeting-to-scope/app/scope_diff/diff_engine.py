"""Compare follow-up meeting scope strictly against the human-approved baseline."""

from __future__ import annotations

import re

from app.core.schemas import (
    ChangeReport,
    EstimateSummary,
    ScopeChangeItem,
    StructuredRequirement,
)

_WORD_RE = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> set[str]:
    stop = {"the", "a", "an", "to", "for", "and", "or", "in", "on", "of", "with", "be", "is"}
    return {t for t in _WORD_RE.findall(text.lower()) if len(t) >= 3 and t not in stop}


def _jaccard(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def compare_against_approved_baseline(
    *,
    baseline_version: int,
    new_version: int,
    baseline_reqs: list[StructuredRequirement],
    new_reqs: list[StructuredRequirement],
    baseline_estimate: EstimateSummary,
    new_estimate: EstimateSummary,
    hourly_rate: float,
) -> ChangeReport:
    """Detect added, modified, removed, and out-of-scope items vs approved baseline."""
    base_hours_by_req: dict[str, float] = {}
    for t in baseline_estimate.tasks:
        base_hours_by_req[t.req_id] = base_hours_by_req.get(t.req_id, 0.0) + t.likely_hours

    new_hours_by_req: dict[str, float] = {}
    for t in new_estimate.tasks:
        new_hours_by_req[t.req_id] = new_hours_by_req.get(t.req_id, 0.0) + t.likely_hours

    matched_base_ids: set[str] = set()
    changes: list[ScopeChangeItem] = []

    for nr in new_reqs:
        # Match by req_id first, otherwise best Jaccard similarity >= 0.35
        matched = next((br for br in baseline_reqs if br.req_id == nr.req_id), None)
        if matched is None:
            best_score = 0.0
            for br in baseline_reqs:
                if br.req_id in matched_base_ids:
                    continue
                sim = _jaccard(f"{br.title} {br.description}", f"{nr.title} {nr.description}")
                if sim > best_score:
                    best_score = sim
                    matched = br if sim >= 0.32 else None

        new_hrs = new_hours_by_req.get(nr.req_id, 0.0)

        if matched is None:
            # Determine if this is an out-of-scope addition (external integration / new module / explicit change request)
            low_txt = f"{nr.title} {nr.description}".lower()
            is_out_of_scope = any(
                kw in low_txt
                for kw in (
                    "erp",
                    "netsuite",
                    "salesforce",
                    "mobile app",
                    "new module",
                    "additional",
                    "extra",
                    "phase 2",
                    "sync",
                )
            )
            ctype = "out_of_scope" if is_out_of_scope else "added"
            changes.append(
                ScopeChangeItem(
                    change_type=ctype,  # type: ignore[arg-type]
                    req_id=nr.req_id,
                    title=nr.title,
                    details=(
                        f"Not present in approved baseline v{baseline_version}: {nr.description}"
                        + (f" (Quote: '{nr.source_quote[:100]}')" if nr.source_quote else "")
                    ),
                    hour_delta_likely=round(new_hrs, 1),
                    cost_delta_likely=round(new_hrs * hourly_rate, 2),
                    requires_change_order=is_out_of_scope,
                )
            )
        else:
            matched_base_ids.add(matched.req_id)
            old_hrs = base_hours_by_req.get(matched.req_id, 0.0)
            sim_desc = _jaccard(matched.description, nr.description)
            if sim_desc < 0.72 or abs(new_hrs - old_hrs) >= 1.0 or matched.status != nr.status:
                delta = round(new_hrs - old_hrs, 1)
                changes.append(
                    ScopeChangeItem(
                        change_type="modified",
                        req_id=nr.req_id,
                        title=nr.title,
                        details=(
                            f"Updated vs baseline {matched.req_id}: '{matched.description[:90]}' -> "
                            f"'{nr.description[:90]}'"
                        ),
                        hour_delta_likely=delta,
                        cost_delta_likely=round(delta * hourly_rate, 2),
                        requires_change_order=delta > 4.0,
                    )
                )

    for br in baseline_reqs:
        if br.req_id not in matched_base_ids:
            old_hrs = base_hours_by_req.get(br.req_id, 0.0)
            changes.append(
                ScopeChangeItem(
                    change_type="removed",
                    req_id=br.req_id,
                    title=br.title,
                    details=f"Removed or descoped compared to approved baseline v{baseline_version}.",
                    hour_delta_likely=round(-old_hrs, 1),
                    cost_delta_likely=round(-old_hrs * hourly_rate, 2),
                    requires_change_order=False,
                )
            )

    net_hours = round(
        new_estimate.total_likely_hours - baseline_estimate.total_likely_hours, 1
    )
    net_cost = round(net_hours * hourly_rate, 2)
    oos_count = sum(1 for c in changes if c.change_type == "out_of_scope")

    summary = (
        f"Compared v{new_version} against approved baseline v{baseline_version}: "
        f"{sum(1 for c in changes if c.change_type == 'added')} added, "
        f"{sum(1 for c in changes if c.change_type == 'modified')} modified, "
        f"{sum(1 for c in changes if c.change_type == 'removed')} removed, "
        f"{oos_count} out-of-scope (Change Order recommended). "
        f"Net effort delta: {net_hours:+.1f}h ({net_cost:+.2f} {new_estimate.currency})."
    )

    return ChangeReport(
        baseline_version=baseline_version,
        new_version=new_version,
        changes=changes,
        net_hour_delta_likely=net_hours,
        net_cost_delta_likely=net_cost,
        out_of_scope_count=oos_count,
        summary=summary,
    )
