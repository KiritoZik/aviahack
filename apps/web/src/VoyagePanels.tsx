import { useState, type ReactNode } from "react";
import { ArrowDownToLine, ArrowRight, ArrowUpFromLine, Box, Check, ChevronDown, MapPin, Route, ShieldAlert, Ship } from "lucide-react";
import { LegLimits, PassageStatus } from "./CarrierReplan";
import { DispatchDepth, dispatchDepthMargin } from "./DispatchDepth";
import { DispatcherSounding, EvidenceDetails } from "./Forecast";
import { LotExecution, selectedLotState } from "./LotExecution";
import { SeasonalEvidence } from "./SeasonalEvidence";
import { nodeLabel, number, rub, stamp, tonnes } from "./presentation";
import { season, voyageDetail, type Voyage, type useMapCalculation } from "./voyages";
import type { Action, Snapshot } from "./contracts";
import type { Calculation, CarrierLink } from "./carrier-api";

export type Destination = "carrier" | "history" | "risk" | "seasonal" | "diagnostics" | "recommendations" | "forecast" | "plan";

export interface PanelProps {
  snapshot: Snapshot;
  basin: string;
  lot?: string;
  onLot: (id: string) => void;
  link?: CarrierLink;
  actions: Action[];
  voyages: Voyage[];
  selected?: Voyage;
  recommended?: Voyage;
  preview?: Voyage;
  state: ReturnType<typeof useMapCalculation>;
  go: (target: Destination) => void;
  showSources: () => void;
  showOnMap: (voyage: Voyage) => void;
  choose: (voyage: Voyage) => void;
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return <div><dt>{label}</dt><dd>{children}</dd></div>;
}

export function Summary({ snapshot, lot, onLot, basin, actions, state, go, link, selected, preview }: PanelProps) {
  const current = selectedLotState(snapshot, lot);
  const schedule = snapshot.scheduled_voyages?.find(item => item.lot === current?.lot_id && item.baseline);
  const original = schedule?.actions ?? snapshot.risk?.baseline.actions ?? [];
  const first = original[0];
  const last = original.at(-1);
  const allocation = snapshot.allocation?.rows.find(row => row.lot === current?.lot_id);
  const cargo = allocation?.cargo_label ?? snapshot.cargos[current?.cargo ?? snapshot.cargo] ?? "Поставка";
  const isPrimary = current?.lot_id === snapshot.risk?.lot;
  const plan = state.calculation?.status === "conditional" ? undefined : state.calculation?.baseline;
  const booked = state.saved?.rows.find(row => row.lot === current?.lot_id);
  const due = isPrimary ? snapshot.risk?.expected_kg
    : plan?.rows.find(row => row.lot === current?.lot_id)?.delivered_kg ?? allocation?.baseline_kg;
  const stops = actions.length ? [actions[0].origin, ...actions.map(item => item.destination)] : [];
  const destination = nodeLabel(current?.point ?? snapshot.point, snapshot.points);
  const carriers = [...new Set(schedule?.actions.flatMap(leg => leg.carriers) ?? [])];
  const bookingLabel = link?.decisionId ? (state.episode ? "Открыть решение и акты" : "Открыть сохранённое решение") : "Перепланировать общий рейс";
  return <>
    <header className="voyage-heading">
      <div><h3>{cargo}</h3><p><MapPin size={15}/>{destination} <span>·</span> {state.episode ? basin : "Река " + basin}</p></div>
      <button type="button" className="voyage-primary" onClick={() => go("carrier")}><Route size={17}/>{bookingLabel}</button>
    </header>
    <dl className="voyage-figures voyage-facts">
      <div className="voyage-figure"><dt><span className="voyage-figure-icon"><Box size={18}/></span>{current ? "Масса партии" : "Масса по плану"}</dt><dd>{tonnes(current?.obligation_kg ?? snapshot.totals.season_kg)}</dd></div>
      <div className="voyage-figure"><dt><span className="voyage-figure-icon"><ArrowUpFromLine size={18}/></span>Отправление по плану</dt><dd>{stamp(first?.start ?? null)}</dd></div>
      <div className="voyage-figure"><dt><span className="voyage-figure-icon"><ArrowDownToLine size={18}/></span>Прибытие по плану</dt><dd>{stamp(last?.end ?? null)}</dd></div>
      <div className="voyage-figure"><dt><span className="voyage-figure-icon"><Ship size={18}/></span>Перевозчик</dt><dd>{carriers.join(", ") || "Не указан"}</dd></div>
    </dl>
    <section className="voyage-brief">
      <header className="voyage-section-head"><h2>{current ? "Прогноз по партии" : "Прогноз поставки"}</h2><p>{(!isPrimary && !state.episode ? schedule?.label : selected?.label) ?? schedule?.label ?? "Календарь поставки"}</p></header>
      {preview && <p className="voyage-preview">Предпросмотр · {preview.plan ? "весь манифест" : "партия"} · {voyageDetail(preview)} · приёмка {stamp(preview.arrival)}</p>}
      {stops.length > 0 && <ol className="voyage-stops">{stops.map((point, i) => point !== stops[i - 1] && <li key={i}>{nodeLabel(point, snapshot.points)}</li>)}</ol>}
      <dl className="voyage-definitions">
        <Row label={booked ? "По партии к сроку при бронировании" : "Доставка к сроку по исходному рейсу"}>{tonnes(booked?.delivered_kg ?? due ?? null)}</Row>
        <Row label="Срок поставки">{stamp(schedule?.deadline ?? snapshot.risk?.deadline ?? null)}</Row>
        {!current && <>
          <Row label="План к дате">{tonnes(snapshot.totals.due_kg)}</Row>
          <Row label="Фактически принято">{tonnes(snapshot.totals.accepted_kg)}</Row>
          <Row label="Осталось">{tonnes(snapshot.totals.remaining_kg)}</Row>
        </>}
      </dl>
    </section>
    {state.saved && <p className="voyage-saved">План всего манифеста при бронировании · {tonnes(state.saved.delivered_kg)} к сроку · {rub(state.saved.direct_cost_rub)}</p>}
    <LotExecution snapshot={snapshot} selectedLot={lot} onLot={onLot} showManifest/>
    <DispatcherSounding items={snapshot.evidence}/>
    {!!snapshot.allocation && <section className="voyage-cargo">
      <header className="voyage-section-head"><h2>Партии в расчёте общей загрузки</h2></header>
      <dl className="voyage-figures">{snapshot.allocation.rows.map(row => <div key={row.lot} className="voyage-figure">
        <dt><button className="voyage-text-button" onClick={() => onLot(row.lot)}>{row.cargo_label}</button></dt>
        <dd>{tonnes(row.requested_kg)}<small>в заявке</small></dd>
      </div>)}</dl>
    </section>}
    <div className="voyage-actions">
      <button className="voyage-text-button" onClick={() => go("seasonal")}>Сезонные сценарии</button>
      <button className="voyage-text-button" onClick={() => go("plan")}>План и акты</button>
    </div>
  </>;
}

function bindingRoadLimit({ baseline, trips, status }: Calculation) {
  if (status !== "partial" || trips.length !== 1 || baseline.moves.length !== 1
    || baseline.retained_moves?.length || !baseline.remaining_kg) return;

  // Only summarise the order when the loaded vehicle actually reaches its gross limit.
  // Axle, volume, stock and other restrictions keep their own solver explanations.
  const [move] = baseline.moves;
  return move.leg_limits?.find(row => row.limit_kind === "road" && row.status !== "unknown"
    && row.max_kg === move.kg && row.empty_mass_kg != null && row.gross_limit_kg === row.empty_mass_kg + move.kg);
}

export function routeRisk(snapshot: Snapshot, calc?: Calculation) {
  const { risk } = snapshot;
  if (risk && risk.status !== "fulfilled" && (risk.shortfall_kg || risk.status === "conditional")) {
    const margin = dispatchDepthMargin(snapshot, risk.baseline);
    const shallow = margin != null && margin < 0;
    return {
      segment: risk.segment,
      label: shallow ? "Мелководье" : risk.status === "conditional" ? "Недостаточно данных" : "Риск недопоставки",
      detail: risk.baseline.reasons[0] ?? risk.missing[0] ?? risk.basis,
      kg: risk.shortfall_kg,
    };
  }
  if (!calc || calc.status === "fulfilled") return;
  const { baseline } = calc;
  const road = bindingRoadLimit(calc);
  if (road?.gross_limit_kg == null || road.empty_mass_kg == null) {
    if (!baseline.remaining_kg && calc.status !== "conditional") return;
    const limit = calc.trips.flatMap(trip => trip.leg_limits ?? [])
      .find(row => row.status === "unknown" || row.max_kg === 0);
    if (!limit) return;
    const labels = { ice: "Лёд", depth: "Глубина", wind: "Ветер", air: "Допуск к полёту", road: "Допуск на зимник",
      transfer: "Перевалка", resource: "Ресурс недоступен" };
    const unknown = limit.status === "unknown";
    return { segment: limit.segment, label: unknown ? "Недостаточно данных" : labels[limit.limit_kind],
      detail: limit.reason, kg: unknown ? null : baseline.remaining_kg };
  }

  const requested = baseline.rows.reduce((sum, row) => sum + row.requested_kg, 0);
  const detail = `Лимит полной массы — ${tonnes(road.gross_limit_kg)}. Автомобиль без груза весит ${tonnes(road.empty_mass_kg)}. `
    + `За рейс можно перевезти ${tonnes(road.max_kg)} из ${tonnes(requested)}. `
    + `Для оставшихся ${tonnes(baseline.remaining_kg)} нужен ещё один рейс или повышение лимита.`;
  return { segment: road.segment, label: "Лимит полной массы", detail, kg: baseline.remaining_kg };
}

export function Risks({ snapshot, go, state, showSources, selected, recommended }: PanelProps) {
  const { risk } = snapshot;
  const calc = state.calculation;
  const restriction = routeRisk(snapshot, calc);
  const reasons = risk?.baseline.reasons ?? (restriction ? [restriction.detail] : calc?.baseline.rows.flatMap(row => row.reasons) ?? []);
  const affected = calc?.baseline.rows.filter(row => row.remaining_kg > 0) ?? snapshot.allocation?.rows.filter(row => row.remaining_kg > 0) ?? [];
  const loss = risk ? risk.shortfall_kg : calc?.status === "conditional" ? null : calc?.baseline.remaining_kg;
  const comparison = selected?.id === risk?.baseline.id ? recommended : selected;
  const until = risk ? risk.latest_start : selected?.latest;
  const primary = snapshot.lot_states?.find(lot => lot.lot_id === risk?.lot);
  const depth = risk && dispatchDepthMargin(snapshot, risk.baseline);
  const causes = depth != null && depth < 0 ? ["Мелководье"] : [...new Set(reasons)];
  const limit = risk?.baseline.reasons[0] ?? risk?.segment;
  return <section className="voyage-risks">
    <header className="voyage-section-head"><h2><ShieldAlert size={18}/>Риски перевозки</h2></header>
    {causes.length > 0 && <ul className="voyage-navigation-risks">{causes.map(reason => <li key={reason}>{reason}</li>)}</ul>}
    <dl className="voyage-definitions">
      <Row label="Недопоставка по исходному рейсу">{tonnes(loss ?? null)}</Row>
      {comparison && <Row label={"Остаток · " + comparison.label}>{tonnes(comparison.remainingKg)}</Row>}
      <Row label={risk?.timing_basis === "expired_schedule" ? "Срок подготовки прошёл" : "Начать подготовку до"}>{until ? stamp(until) : "Нет доступного старта"}</Row>
    </dl>
    {risk && <div className="voyage-risk-note"><h3>Ограничение исходного рейса</h3><PassageStatus status={risk.baseline.status}/><p>{limit}</p>
      {risk.missing.map(text => <p key={text}>{text}</p>)}</div>}
    {primary && risk && !!loss && <p>Под риском · {snapshot.cargos[primary.cargo]} · {tonnes(loss)}</p>}
    {affected.length > 0 && <><h3>{calc ? "Затронутые партии" : "Остатки при совместной загрузке"}</h3><ul>{affected.map(row => <li key={row.lot}>{row.cargo_label} · {tonnes(row.remaining_kg)} остатка</li>)}</ul></>}
    {calc?.trips.map(trip => {
      const limits = trip.leg_limits?.filter(limit => limit.status === "unknown" || limit.max_kg === 0
        || limit.limit_kind === "road" || limit.limit_kind === "ice" || limit.limit_kind === "air");
      return limits?.length ? <div className="voyage-risk-note" key={trip.path_id}>
        <h3>{trip.label}</h3><PassageStatus status={trip.status}/><LegLimits limits={limits}/>
      </div> : null;
    })}
    {!risk && !calc && !state.pending && <p>{snapshot.totals.missing_reason || "Для выбранной поставки нет расчёта риска."}</p>}
    <div className="voyage-actions">
      <button className="voyage-text-button" onClick={showSources}>Источники и время доступности</button>
      <button className="voyage-primary" onClick={() => go(state.episode ? "carrier" : "risk")}>Подробный анализ рисков <ArrowRight size={16}/></button>
      {!state.episode && <button className="voyage-text-button" onClick={() => go("diagnostics")}>Лента и первый сигнал</button>}
    </div>
  </section>;
}

export function Routes(props: PanelProps) {
  const { voyages, selected, state, snapshot, showOnMap, choose, go } = props;
  const [expanded, setExpanded] = useState<"conditions" | "choices" | null>(props.preview ? "choices" : null);
  const target = state.calculation
    ? state.calculation.baseline.rows.reduce((kg, row) => kg + row.requested_kg, 0)
    : selectedLotState(snapshot, snapshot.risk?.lot)?.obligation_kg;
  const primaryCargo = snapshot.cargos[snapshot.cargo];
  return <>
    {props.preview && <p className="voyage-saved">На карте · {props.preview.label} · {voyageDetail(props.preview)}</p>}
    <div className="voyage-decision-switch" role="group" aria-label="Действия с вариантами">
      <button className="voyage-decision-trigger" aria-expanded={expanded === "conditions"} onClick={() => setExpanded(expanded === "conditions" ? null : "conditions")}>
        <span>Условия корректировки <small>(сроки и допуски)</small></span><ChevronDown size={18}/></button>
      {expanded === "conditions" && <section className="voyage-conditions">
        {voyages.map(item => <details className="detail" key={item.id}>
          <summary>{item.label} · {item.status}</summary>
          <p>Крайний старт · {stamp(item.latest)}</p>{item.reasons.map((reason,i) => <p key={i}>{reason}</p>)}
          {item.plan?.moves.map(move => <LegLimits key={move.path_id} limits={move.leg_limits ?? []}/>)}
        </details>)}
        <button className="voyage-text-button" onClick={props.showSources}>Открыть источники</button>
      </section>}
      <button className="voyage-decision-trigger" aria-expanded={expanded === "choices"} onClick={() => setExpanded(expanded === "choices" ? null : "choices")}>
        <span>Сравнение вариантов <small>(груз и затраты)</small></span><ChevronDown size={18}/></button>
      {expanded === "choices" && <section className="voyage-option-list">
        {voyages.length === 0 && <p>К этому срезу нет рассчитанных рейсов. Проверьте допуски и доступность ресурсов.</p>}
        {voyages.map((item,index) => <article key={item.id} className="voyage-option-card" data-working={selected?.id === item.id}>
          <header><p className="voyage-option-kind">{item.kind}</p><h3>{item.title}</h3></header>
          <p className="voyage-option-result"><strong>{tonnes(item.deadlineKg)}</strong><span>Груз к сроку</span></p>
          <dl className="voyage-definitions">
            <Row label="К сроку / по плану">{tonnes(item.deadlineKg)} / {tonnes(target ?? null)}</Row>
            <Row label="Остаток">{tonnes(item.remainingKg)}</Row>
            <Row label="Ожидаемая приёмка">{stamp(item.arrival)}</Row>
            <Row label="Прямые затраты">{item.cost == null ? "Нет расчёта" : rub(item.cost)}</Row>
            <Row label="Состояние рейса">{item.status}</Row>
          </dl>
          <details className="detail"><summary>Рейс и затраты</summary>
            <p>{item.plan ? "Совместная загрузка" : primaryCargo} · {item.label}</p>
            {item.option && item.cost != null && <p>Выбранный рейс · {tonnes(item.option.kg)} за {rub(item.option.cost_rub)}
              {item.cost > item.option.cost_rub && snapshot.risk && <> · исходный рейс {rub(snapshot.risk.baseline.cost_rub)}</>}</p>}
            {item.actions.map((action,i) => <p key={i}>{nodeLabel(action.origin)} → {nodeLabel(action.destination)} · {stamp(action.start)} — {stamp(action.end)}</p>)}
            {item.plan && <p>Полная модельная стоимость · {rub(item.plan.total_cost_rub)}.
              {item.plan.shortfall_cost_rub != null && <> Последствия остатка · {rub(item.plan.shortfall_cost_rub)}.</>}</p>}
            <p>Ставки учебного сценария.</p>
            {item.plan && <button className="voyage-text-button" onClick={() => choose(item)}>Сравнить политики и затраты</button>}
          </details>
          <footer className="voyage-option-actions">
            {index === 0 && <span className="voyage-option-current"><Check size={15}/>Исходный план</span>}
            {index === 0 && <button className="voyage-text-button" onClick={() => setExpanded("conditions")}>Посмотреть условия</button>}
            {index > 0 && item.actions.length > 0 && item.option?.status !== "excluded" && <button className="voyage-option-choose" onClick={() => choose(item)}>К общему расчёту</button>}
            {item.actions.length > 0 && <button className="voyage-option-map" onClick={() => showOnMap(item)}><MapPin size={15}/>Маршрут на карте</button>}
          </footer>
        </article>)}
      </section>}
    </div>
    <button className="voyage-primary" onClick={() => go("carrier")}><Route size={17}/>Три политики и бронирование</button>
    {!state.episode && <button className="voyage-text-button" onClick={() => go("recommendations")}>Рейсы, распределение и журнал</button>}
  </>;
}

export function Indicators({ snapshot, selected, state, go, showOnMap, voyages, showSources }: PanelProps) {
  const episode = state.episode;
  const moves = [...(selected?.plan?.moves ?? []), ...(selected?.plan?.retained_moves ?? [])];
  const limits = moves.flatMap(move => move.leg_limits ?? []);
  const road = limits.find(limit => limit.limit_kind === "road")
    ?? state.calculation?.trips.flatMap(trip => trip.leg_limits ?? []).find(limit => limit.limit_kind === "road");
  const ice = snapshot.evidence.filter(item => /ледо|льда|вскрыти|ледян|ледов/i.test(item.measure));
  const scheduled = snapshot.scheduled_voyages?.find(item => item.path_id === selected?.option?.id);
  const draft = scheduled?.actions.find(action => action.draft_cm != null)?.draft_cm;
  const margin = dispatchDepthMargin(snapshot, selected?.option ?? null);
  return <div className="voyage-metrics">
    <section className="voyage-ice">
      <h3>{episode === "winter" ? "Зимник" : episode === "air" ? "Борт и площадки" : "Сезон и лёд"}</h3>
      <dl className="voyage-definitions">
        <Row label="Время года на дату среза">{season(snapshot.as_of)}</Row>
        {episode === "winter" && <>
          <Row label="Лимит полной массы">{tonnes(road?.gross_limit_kg ?? null)}</Row>
          <Row label="Полезная нагрузка">{tonnes(road?.max_kg ?? null)}</Row>
          <Row label="Назначено к сроку">{tonnes(selected?.deadlineKg ?? null)}</Row>
        </>}
        {episode === "air" && <Row label="Подтверждённый объём">{tonnes(selected?.deadlineKg ?? null)}</Row>}
      </dl>
      {!episode && (ice.length ? ice.map((record, index) => <EvidenceDetails item={record} key={index}/>)
        : <p className="carrier-replan-context">На этом срезе нет ледового прогноза для участка.</p>)}
      {episode && <SeasonalEvidence episode={episode} asOf={snapshot.as_of} scenarioId={snapshot.scenario_id} calculation={state.calculation} {...state.evidenceAccess}/>}
      {episode === "autumn" && moves.map(move => <div key={move.path_id}>
        <h3>{move.label}</h3><p>Выход · {stamp(move.actions?.[0]?.start ?? null)}</p>
        <p>Осадка при загрузке · {move.draft_cm == null ? "Нет данных" : number.format(move.draft_cm) + " см"}</p>
        <LegLimits loadKg={move.booked_kg ?? move.kg} limits={move.leg_limits ?? []}/>
      </div>)}
    </section>
    {!episode && <>
      <DispatchDepth snapshot={snapshot} selected={selected?.option ?? null}
        options={voyages.flatMap(item => item.option ? [item.option] : [])}
        onSelect={id => { const voyage = voyages.find(item => item.id === id); if (voyage) showOnMap(voyage); }}/>
      <dl className="voyage-definitions">
        <Row label="Плановая осадка">{draft != null ? number.format(draft) + " см" : "Уточнить по загрузке"}</Row>
        <Row label="Запас на маршруте">{margin != null ? number.format(margin) + " см" : "Нужен местный промер"}</Row>
      </dl>
      {selected?.plan && moves.map(move => <details className="voyage-explanation" key={move.path_id}>
        <summary>{move.label} · осадка и допуски</summary>
        <p>Осадка при загрузке · {move.draft_cm == null ? "Нет данных" : number.format(move.draft_cm) + " см"}</p>
        <LegLimits loadKg={move.booked_kg ?? move.kg} limits={move.leg_limits ?? []}/>
      </details>)}
      <button className="voyage-text-button" onClick={() => go("forecast")}>Прогноз, качество и поздние сведения</button>
    </>}
    <section className="voyage-supply"><h3>План по пункту и грузу</h3>
      <p>{nodeLabel(snapshot.point, snapshot.points)} · {snapshot.cargos[snapshot.cargo] ?? snapshot.cargo} · все партии этого груза</p>
      <dl className="voyage-definitions">
        <Row label="План к выбранной дате">{tonnes(snapshot.totals.due_kg)}</Row>
        <Row label="Принято к выбранной дате">{tonnes(snapshot.totals.accepted_kg)}</Row>
        <Row label="Оставшийся объём">{tonnes(snapshot.totals.remaining_kg)}</Row>
      </dl>
    </section>
    <button className="voyage-text-button" onClick={showSources}>Источники и допущения</button>
    <button className="voyage-text-button" onClick={() => go("seasonal")}>Сезонные сценарии</button>
  </div>;
}
