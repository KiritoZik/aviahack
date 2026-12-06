from arcticflow.monitoring.facts import lot_states, shipments
from contracts.decision import Bundle, ScheduledLeg, ScheduledVoyage, Snapshot, Totals
from forecast.evidence import known_reports
from forecast.river import forecast, passage_depth_windows
from logistics.risks.contingency import plan_contingency
from logistics.risks.decision import evaluate
from logistics.routing.allocation import allocate


def scheduled_voyages(bundle, visible_lots):
    """Project original schedules even when no feasible assignment remains."""
    manifest = shipments(bundle)
    manifest[bundle.shipment.lot] = bundle.shipment
    carriers = {resource.id: resource.carrier for resource in bundle.resources}
    voyages = []
    for state in visible_lots:
        shipment = manifest[state.lot_id]
        for path in [shipment.baseline, *shipment.alternatives, *shipment.contingency_paths]:
            actions = [
                ScheduledLeg(
                    segment=leg.segment, origin=leg.origin, destination=leg.destination,
                    mode=leg.mode, operation=leg.operation, resources=leg.resources,
                    start=leg.start, end=leg.end,
                    carriers=[carriers[rid] for rid in leg.resources if rid in carriers],
                    draft_cm=round(leg.draft_m * 100, 4) if leg.draft_m is not None else None,
                )
                for leg in path.legs
            ]
            voyages.append(ScheduledVoyage(
                lot=state.lot_id, path_id=path.id, label=path.label, deadline=shipment.deadline,
                baseline=path is shipment.baseline, actions=actions,
            ))
    return voyages


def snapshot(bundle: Bundle, as_of, point: str, cargo: str, revision: str | None = None) -> Snapshot:
    if (
        bundle.known_at > as_of
        or point not in bundle.points
        or cargo not in bundle.cargos
    ):
        raise ValueError("Срез или фильтр недоступен")
    plans = [
        p
        for p in bundle.plans
        if p.known_at <= as_of and (p.point, p.cargo) == (point, cargo)
    ]
    plan = max(plans, key=lambda p: p.known_at, default=None)
    acts = {}
    for r in sorted(bundle.receipts, key=lambda r: r.known_at):
        if (r.point, r.cargo) == (point, cargo) and max(
            r.occurred_at, r.known_at
        ) <= as_of:
            acts[(r.act_id, r.lot, r.kind)] = r
    final = [r for r in acts.values() if r.kind == "final" and r.node == point]
    complete = (point, cargo) in bundle.complete_pairs
    accepted = sum(r.kg for r in final) if complete else None
    due = (
        sum(kg for date, kg in plan.schedule.items() if date <= as_of) if plan else None
    )
    totals = Totals(
        plan_version=plan.version if plan else None,
        season_kg=plan.season_kg if plan else None,
        due_kg=due,
        accepted_kg=accepted,
        gap_kg=max(0, due - accepted) if complete and plan else None,
        remaining_kg=max(0, plan.season_kg - accepted) if complete and plan else None,
        completeness="complete" if plan and complete else "unknown",
        missing_reason=None
        if plan and complete
        else "Нет полного календаря или реестра приёмок",
    )
    s = bundle.shipment
    selected = (point, cargo) == (s.point, s.cargo)
    reports = known_reports(bundle.evidence, as_of) if selected else []
    forecasts = {series.segment: forecast(series, as_of) for series in bundle.hydro} if selected else {}
    for result in forecasts.values():
        reports.extend(result.reports)
    risk = None
    contingency = None
    if complete and selected and bundle.carrier_template is None:
        lot_receipts = [r for r in final if r.lot == s.lot]
        lot_accepted = sum(r.kg for r in lot_receipts)
        timely_accepted = sum(r.kg for r in lot_receipts if r.occurred_at <= s.deadline)
        risk = evaluate(s, bundle.resources, reports, as_of, lot_accepted,
                        forecasts, timely_accepted=timely_accepted)
        contingency = plan_contingency(s, bundle.contingency, bundle.resources, reports, as_of,
                                       lot_accepted, forecasts, timely_accepted=timely_accepted)
    allocation = (
        allocate(bundle.allocation, bundle.resources, as_of, forecasts=forecasts,
                 reports=reports, receipts=bundle.receipts)
        if bundle.allocation and selected and complete else None
    )
    snapshot_id = f"{bundle.id}/{as_of.isoformat()}/{point}/{cargo}"
    visible_lots = lot_states(bundle, as_of, point, cargo)
    return Snapshot(
        scheduled_voyages=scheduled_voyages(bundle, visible_lots),
        scenario_id=bundle.id,
        snapshot_id=f"{snapshot_id}/{revision}" if revision else snapshot_id,
        revision=revision,
        allocation=allocation,
        lot_states=visible_lots,
        contingency=contingency,
        depth_windows=passage_depth_windows([s.baseline, *s.alternatives], forecasts) if selected else [],
        origin_class=bundle.origin_class,
        as_of=as_of,
        point=point,
        cargo=cargo,
        points=bundle.points,
        cargos=bundle.cargos,
        totals=totals,
        receipts=list(acts.values()),
        evidence=reports,
        published_facts=[f for f in bundle.published_facts if max(f.known_at, f.as_at) <= as_of],
        risk=risk,
    )
