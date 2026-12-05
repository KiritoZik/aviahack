import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { CarrierRequestError, carrierPlanLabels, carrierRequest, decisionUrl, getStoredReplay, readCarrierToken, saveCarrierToken } from "./carrier-api";
import type { Acceptance, Calculation, CarrierLimit, CarrierLink, Decision, Demo, ManualSoundingInput, ObservationInput, Plan, PlanKind, PlanningJob, PlanningRun, Preview, SoundingReach, WorkingResult } from "./carrier-api";
import { Contingency } from "./Contingency";
import type { Snapshot } from "./contracts";
import { LotExecution, selectedLotState } from "./LotExecution";
import { RiskEvidence, SourceLink } from "./Forecast";
import { Icon } from "./icons";
import { nodeLabel, number, rub, stamp, tonnes, yanaId } from "./presentation";
import "./carrier-replan.css";

function value(form: FormData, name: string) {
  return String(form.get(name) ?? "").trim();
}

function utc(value: string) {
  const parsed = new Date(`${value}Z`);
  return Number.isFinite(parsed.valueOf()) ? parsed.toISOString() : "";
}

function sourceDates(form: FormData, occurredName: string) {
  const occurred_at = utc(value(form, occurredName));
  const published_at = utc(value(form, "published_at"));
  const known_at = utc(value(form, "known_at"));
  const source_ref = value(form, "source_ref");
  if (!occurred_at || !published_at || !known_at || !source_ref || occurred_at > published_at || published_at > known_at) {
    throw new Error("Укажите источник и время UTC в порядке «событие → публикация → доступность».");
  }
  return { occurred_at, published_at, known_at, source_ref };
}

function localClock(value?: string | null) {
  return value ? new Date(value).toISOString().slice(0, 19) : undefined;
}

function SourceFields({ observation, time, onTime, onKnown }: { observation?: Omit<ObservationInput, "depth_cm">; time?: string | null; onTime?: (value: string) => void; onKnown?: (value: string) => void }) {
  return <>
    <label className="carrier-replan-field">{observation ? "Время промера, UTC" : "Время приёмки, UTC"}<input name={observation ? "observed_at" : "occurred_at"} type="datetime-local" step="1" defaultValue={localClock(observation?.observed_at ?? time)} onChange={event => onTime?.(event.target.value)} required/></label>
    <label className="carrier-replan-field">Опубликовано, UTC<input name="published_at" type="datetime-local" step="1" defaultValue={localClock(observation?.published_at ?? time)} required/></label>
    <label className="carrier-replan-field">Доступно с, UTC<input name="known_at" type="datetime-local" step="1" defaultValue={localClock(observation?.known_at ?? time)} onChange={event => onKnown?.(event.target.value)} required/></label>
    <label className="carrier-replan-field">{observation ? "Источник промера" : "Источник или номер акта"}<input name="source_ref" maxLength={500} defaultValue={observation?.source_ref} required/></label>
  </>;
}

function ReceiptFields({ decision, lotId, token, asOf, saving, refresh }: {
  decision: Decision; lotId: string; token: string; asOf: string; saving: boolean; refresh: number;
}) {
  const planned = decision.plan.acceptance_at;
  const initialTime = planned && Date.parse(planned) > Date.parse(asOf) ? planned : asOf;
  const [clock, setClock] = useState(localClock(initialTime) ?? "");
  const [known, setKnown] = useState(localClock(initialTime) ?? "");
  const dates = clock + "/" + known;
  const [result, setResult] = useState<{ dates: string; kg?: number; error?: string }>();
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!clock || !known) return;
    const controller = new AbortController();
    const query = new URLSearchParams({ as_of: asOf, occurred_at: new Date(clock + "Z").toISOString(), lot_id: lotId, known_at: new Date(known + "Z").toISOString() });
    carrierRequest<number>(`/decisions/${encodeURIComponent(decision.id)}/acceptance-limit?${query}`, token, undefined, controller.signal)
      .then(kg => { if (!controller.signal.aborted) setResult({ dates, kg }); })
      .catch(error => { if (!controller.signal.aborted) setResult({ dates, error: message(error) }); });
    return () => controller.abort();
  }, [decision.id, token, lotId, asOf, clock, known, dates, retry, refresh]);
  const current = result?.dates === dates ? result : undefined;
  return <>
    <label className="carrier-replan-field">Принято, кг<input name="accepted_kg" type="number" min="1" max={current?.kg} step="1" required/></label>
    <SourceFields time={initialTime} onTime={setClock} onKnown={setKnown}/>
    <div className="carrier-replan-actions carrier-replan-wide">
      <button className="button primary" disabled={!current?.kg || saving} type="submit">{saving ? "Запись…" : "Записать приёмку"}</button>
      {current?.error ? <span role="alert">{current.error} <button type="button" onClick={() => setRetry(i => i + 1)}>Проверить предел</button></span>
        : <span role="status">{current?.kg == null ? "Проверка допустимого количества…" : `По документам на срезе можно принять ${tonnes(current.kg)}`}</span>}
    </div>
  </>;
}

function ManualSoundingForm({ scenarioId, asOf, demo, disabled, onSubmit, onError }: {
  scenarioId: string; asOf: string; demo?: ObservationInput; disabled: boolean;
  onSubmit: (observation: ManualSoundingInput) => void; onError: (message: string) => void;
}) {
  const [reaches, setReaches] = useState<SoundingReach[]>();
  const [failure, setFailure] = useState("");
  const [reload, setReload] = useState(0);
  const [receiptNumber, setReceiptNumber] = useState(0);
  const [segment, setSegment] = useState("");
  const reach = reaches?.find(item => item.segment === segment) ?? reaches?.[0];
  const initial = demo ?? { observed_at: asOf, published_at: asOf, known_at: asOf, source_ref: "" };

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ scenario_id: scenarioId, as_of: asOf });
    carrierRequest<{ reaches: SoundingReach[] }>(`/sounding-reaches?${params}`, undefined, undefined, controller.signal)
      .then(result => {
        if (!controller.signal.aborted) setReaches(result.reaches);
      }).catch(error => {
        if (!controller.signal.aborted) setFailure(message(error));
      });
    return () => controller.abort();
  }, [scenarioId, asOf, reload]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      const { occurred_at: observed_at, ...source } = sourceDates(form, "observed_at");
      const depth_cm = Number(value(form, "depth_cm"));
      const start = utc(value(form, "valid_from"));
      const end = utc(value(form, "valid_until"));
      if (!value(form, "depth_cm") || !Number.isFinite(depth_cm) || depth_cm < 0 || depth_cm > 1000) {
        throw new Error("Укажите глубину в сантиметрах.");
      }
      if (!start || !end || start < observed_at || end <= start) {
        throw new Error("Период действия должен начаться не раньше измерения и иметь более позднее окончание.");
      }
      if (reach) onSubmit({ schema_version: 2, segment: reach.segment, validity: { start, end }, observed_at, ...source, depth_cm });
    } catch (error) {
      onError(message(error));
    }
  }

  return <details className="carrier-replan-disclosure">
    <summary>Добавить учебный промер</summary>
    {failure && <p role="alert" className="inline-error">{failure} <button type="button" className="small-button" onClick={() => {
      setFailure("");
      setReload(value => value + 1);
    }}>Повторить загрузку участков</button></p>}
    {!reaches && !failure && <p className="carrier-replan-context" role="status">Загружаем участки…</p>}
    {reaches?.length === 0 && <p className="carrier-replan-context">На этом срезе участки манифеста ещё недоступны.</p>}
    {reach && <form className="carrier-replan-block" onSubmit={submit}>
      <fieldset className="carrier-replan-form" disabled={disabled}>
        <label className="carrier-replan-field">Участок<select name="segment" value={reach.segment} onChange={event => setSegment(event.target.value)} required>
          {reaches?.map(item => <option key={item.segment} value={item.segment}>
            {item.segment.startsWith("demo-") ? `${item.trips[0]} · ${item.segment}` : item.segment}
          </option>)}
        </select></label>
        <label className="carrier-replan-field">Новая глубина, см<input name="depth_cm" type="number" min="0" max="1000" step="any" defaultValue={demo?.depth_cm} required/></label>
        <SourceFields observation={initial}/>
        <label className="carrier-replan-field">Действует с, UTC<input name="valid_from" type="datetime-local" step="1" defaultValue={localClock(initial.observed_at)} required/></label>
        <label className="carrier-replan-field">Действует до, UTC<input key={reach.segment} name="valid_until" type="datetime-local" step="1"
          defaultValue={Date.parse(reach.end) > Date.parse(initial.observed_at) ? localClock(reach.end) : undefined} required/></label>
        <p className="carrier-replan-context carrier-replan-wide">По расписанию переходы на участке проходят с {stamp(reach.start)} по {stamp(reach.end)}. Время окончания в период действия не входит.</p>
        <div className="carrier-replan-actions carrier-replan-wide"><button className="button primary" type="submit">Записать промер и рассчитать</button></div>
      </fieldset>
    </form>}
  </details>;
}

function displayTime(time: string | null) {
  return time ? <time dateTime={time}>{stamp(time)}</time> : "Нет даты";
}

const metrics = [
  { label: "Масса к сроку", value: (plan: Plan) => tonnes(plan.delivered_kg) },
  { label: "Дефицит I категории", value: (plan: Plan) => tonnes(plan.critical_shortfall_kg) },
  { label: "Общий остаток", value: (plan: Plan) => tonnes(plan.remaining_kg) },
  { label: "Прямые затраты", value: (plan: Plan) => <>{rub(plan.direct_cost_rub)}{Boolean(plan.retained_moves?.length) && <small>Новые рейсы</small>}</> },
  { label: "Последствия остатка", value: (plan: Plan) => plan.shortfall_cost_rub == null ? "Нет данных" : rub(plan.shortfall_cost_rub) },
  { label: "Полные затраты", value: (plan: Plan) => rub(plan.total_cost_rub) },
  { label: "Крайний старт", value: (plan: Plan) => displayTime(plan.latest_start) },
  { label: "Последняя приёмка", value: (plan: Plan) => displayTime(plan.acceptance_at ?? null) },
];

type PlanColumn = { heading: string; caption: string; plan?: Plan };

function ComparePlans({ columns }: { columns: PlanColumn[] }) {
  return <div className="carrier-replan-scroll"><table className="carrier-replan-comparison" aria-label="Сравнение планов общей загрузки">
    <thead><tr><th scope="col">Показатель</th>{columns.map(column => <th scope="col" key={column.heading + column.caption}>{column.heading}<small>{column.caption}</small></th>)}</tr></thead>
    <tbody>{metrics.map(metric => <tr key={metric.label}><th scope="row">{metric.label}</th>{columns.map(column => <td key={column.heading + column.caption}>{column.plan ? metric.value(column.plan) : "Нет расчёта"}</td>)}</tr>)}</tbody>
  </table></div>;
}

function routeAssignments(plan: Plan, lot: string) {
  return plan.moves.flatMap(move => move.assignments.filter(assignment => assignment.lot === lot).map(assignment => `${move.path_id}:${assignment.kg}`)).sort().join("/");
}

function AffectedLots({ before, after, lot, onLot }: { before?: Plan; after: Plan; lot?: string; onLot: (lot: string) => void }) {
  const prior = new Map(before?.rows.map(row => [row.lot, row]));
  const affected = after.rows.filter(row => prior.get(row.lot)?.delivered_kg !== row.delivered_kg
    || (before && routeAssignments(before, row.lot) !== routeAssignments(after, row.lot)) || row.reasons.length > 0);
  return <>
    <h3>Затронутые партии</h3>
    {affected.length > 0 ? <ul className="carrier-replan-parties">
      {affected.map(row => <li className="carrier-replan-party" key={row.lot}>
        <header><button className="small-button" type="button" aria-pressed={lot === row.lot} onClick={() => onLot(row.lot)}>{row.cargo_label}</button><span className="badge neutral">Приоритет {row.priority}</span></header>
        <dl className="carrier-replan-detail">
          <div><dt>Запрос</dt><dd>{tonnes(row.requested_kg)}</dd></div>
          <div><dt>Остаток</dt><dd>{tonnes(row.remaining_kg)}</dd></div>
          <div><dt>Исходно к сроку</dt><dd>{tonnes(prior.get(row.lot)?.delivered_kg ?? null)}</dd></div>
          <div><dt>По варианту к сроку</dt><dd>{tonnes(row.delivered_kg)}</dd></div>
        </dl>
        {row.reasons.length > 0 && <ul className="carrier-replan-reasons">{row.reasons.map((reason, index) => <li key={`${reason}-${index}`}>{reason}</li>)}</ul>}
      </li>)}
    </ul> : <p className="carrier-replan-status">Распределение по партиям сохранилось.</p>}
  </>;
}

function planLabel(strategy: PlanKind) {
  return carrierPlanLabels[strategy];
}

const limitLabel = { depth: "Глубина", ice: "Лёд", wind: "Ветер", transfer: "Перевалка" };
const evidenceStatus = { observed: "Измерено", scenario: "По сценарию", forecast: "По прогнозу", unknown: "Требуется подтверждение" };

function LegLimits({ limits }: { limits: CarrierLimit[] }) {
  return <ul className="carrier-replan-reasons">{limits.map((leg, index) => <li key={`${leg.limit_kind}-${leg.segment}-${index}`}>
    <p><strong>{leg.segment}</strong> · {limitLabel[leg.limit_kind]} · {evidenceStatus[leg.status]}</p>
    <p>{displayTime(leg.start)} — {displayTime(leg.end)}</p>
    <p>{leg.reason}{leg.depth_cm != null && ` · глубина ${number.format(leg.depth_cm)} см`}
      {leg.required_depth_cm != null && ` · требуется ${number.format(leg.required_depth_cm)} см`}
      {leg.spare_cm != null && ` · запас к порогу ${number.format(leg.spare_cm)} см`}
      {leg.known_at && <> · известно с {displayTime(leg.known_at)}</>}</p>
    {leg.source_ref && <SourceLink source={leg.source_ref}/>}
  </li>)}</ul>;
}

function Assignments({ plan }: { plan: Plan }) {
  const moves = [...plan.moves, ...(plan.retained_moves ?? [])];
  if (!moves.length) return <p className="carrier-replan-status">Назначений нет.</p>;
  const names = new Map(plan.rows.map(row => [row.lot, row.cargo_label]));
  return <ul className="carrier-replan-parties">
    {moves.map((move, index) => <li className="carrier-replan-party" key={`${move.path_id}-${index}`}>
      <header><strong>{move.label}</strong><span className="badge neutral">{tonnes(move.kg)}{move.booked_kg == null && move.volume_m3 != null && ` / ${number.format(move.volume_m3)} м³`}</span></header>
      <p className="carrier-replan-context">Борт {move.resource_id}</p>
      {index >= plan.moves.length && <p className="carrier-replan-context">Бронь подтверждённого рейса сохранена</p>}
      {move.booked_kg != null && <p>Исходная загрузка {tonnes(move.booked_kg)}. К исполнению {tonnes(move.kg)}.</p>}
      {move.reconciliation_notes?.map(note => <p key={note}>{note}</p>)}
      <dl className="carrier-replan-detail">
        <div><dt>Осадка</dt><dd>{number.format(move.draft_cm)} см</dd></div>
        <div><dt>Приёмка</dt><dd>{displayTime(move.acceptance_at)}</dd></div>
        <div><dt>Крайний старт</dt><dd>{displayTime(move.latest_start)}</dd></div>
      </dl>
      <ul className="carrier-replan-reasons">{move.assignments.map(item => <li key={item.lot}>{names.get(item.lot) ?? item.lot} · {tonnes(item.kg)}</li>)}</ul>
      {Boolean(move.actions?.length) && <ol className="carrier-replan-reasons">{move.actions?.map((action, index) => <li key={`${action.segment}-${index}`}>
        {action.operation === "transfer" ? "Перевалка · " : ""}{nodeLabel(action.origin)} → {nodeLabel(action.destination)}
        {" · "}{displayTime(action.start)} — {displayTime(action.end)}
      </li>)}</ol>}
      {Boolean(move.leg_limits?.length) && <details className="carrier-replan-disclosure">
        <summary>Ограничения для этой загрузки</summary>
        <p>При загрузке {tonnes(move.booked_kg ?? move.kg)} · осадка {number.format(move.draft_cm)} см</p>
        <LegLimits limits={move.leg_limits ?? []}/>
      </details>}
    </li>)}
  </ul>;
}

const changes: Record<Calculation["status"], string> = {
  proposal: "Весь объём покрыт",
  partial: "Часть груза остаётся",
  conditional: "Нужны данные о рейсах",
  closed: "Допустимых рейсов нет",
  fulfilled: "Партии уже приняты",
};

function selectedPlan(calculation: Calculation, strategy: PlanKind) {
  return strategy === "baseline" ? calculation.baseline : calculation.plans.find(plan => plan.strategy === strategy);
}

function Outcome({ label, plan, highlighted, unknown, target }: {
  label: string; plan?: Plan; highlighted?: boolean; unknown?: boolean; target: number;
}) {
  const known = Boolean(plan && !unknown);
  const ratio = known && plan && target > 0 ? Math.min(100, 100 * plan.delivered_kg / target) : 0;
  return <article className={`carrier-replan-outcome${highlighted ? " is-updated" : ""}`}>
    <h3>{label}</h3>
    <div className="carrier-replan-outcome-value">
      <strong>{known && plan ? tonnes(plan.delivered_kg) : "—"}</strong>
      <span>{known ? (target > 0 ? `из ${tonnes(target)} к сроку` : "к сроку") : "Объём пока неизвестен"}</span>
    </div>
    <div className="carrier-replan-meter" aria-hidden="true"><i style={{ width: `${ratio}%` }}/></div>
    <dl className="carrier-replan-outcome-stats">
      <div><dt>Дефицит I категории</dt><dd>{known && plan ? tonnes(plan.critical_shortfall_kg) : "—"}</dd></div>
      <div><dt>Полные затраты</dt><dd>{known && plan ? rub(plan.total_cost_rub) : "—"}</dd></div>
      <div><dt>Крайний старт</dt><dd>{displayTime(known ? plan?.latest_start ?? null : null)}</dd></div>
      {known && plan && plan.remaining_kg > 0 && <div><dt>Всего осталось</dt><dd>{tonnes(plan.remaining_kg)}</dd></div>}
    </dl>
  </article>;
}

function Comparison({ result, plan, lot, onLot, onStrategy, canChoose }: {
  result: WorkingResult;
  plan: Plan;
  lot?: string;
  onLot: (lot: string) => void;
  onStrategy: (strategy: PlanKind) => void;
  canChoose: boolean;
}) {
  const titleId = useId();
  const { event, before, after } = result.preview;
  const trips = after.trips.filter(trip => trip.reasons.length > 0 || trip.leg_limits?.length || trip.event_source_ref);
  const beforePlan = selectedPlan(before, plan.strategy);
  const whenBefore = event ? "До промера" : "Исходное сравнение";
  const whenAfter = event ? "После промера" : "На закреплённом срезе";
  const target = plan.rows.reduce((sum, row) => sum + row.requested_kg, 0);
  const showUnknown = after.status === "conditional";
  const isOriginal = plan.strategy === "baseline";
  const moreKg = plan.delivered_kg - after.baseline.delivered_kg;
  const effect = after.effects?.find(row => row.strategy === plan.strategy);
  const savedRub = effect?.modeled_effect_rub ?? 0;
  const summary = !showUnknown && !isOriginal && moreKg > 0
    ? `Ещё ${tonnes(moreKg)} к сроку${savedRub > 0 ? ` · полные затраты ниже на ${rub(savedRub)}` : ""}`
    : after.status === "proposal" || after.status === "partial"
      ? plan.remaining_kg ? `Остаётся ${tonnes(plan.remaining_kg)}` : changes.proposal
      : changes[after.status];
  const columns = [
    { heading: whenBefore, caption: isOriginal ? "Исходный план" : "Выбранная политика", plan: before.status === "conditional" ? undefined : beforePlan },
    { heading: whenAfter, caption: isOriginal ? "Исходный план" : "Выбранная политика", plan: showUnknown ? undefined : plan },
  ];
  const equalVolume = after.same_volume_plans ?? [];
  const scenarios = plan.scenario_costs ?? [];
  const scenarioWeight = scenarios.reduce((sum, item) => sum + item.weight, 0);
  return <section className="panel carrier-replan-card carrier-replan-results" aria-labelledby={titleId}>
    <div className="carrier-replan-card-head">
      <div><h2 id={titleId}>Результат перепланирования</h2><p className="carrier-replan-context" aria-live="polite">{summary}</p></div>
      {after.plans.length > 0 && <label className="carrier-replan-field carrier-replan-policy">Политика<select value={plan.strategy} disabled={!canChoose} onChange={event => {
        const strategy = [...after.plans, after.baseline].find(item => item.strategy === event.target.value)?.strategy;
        if (strategy) onStrategy(strategy);
      }}>{[...after.plans, after.baseline].map(item => <option key={item.strategy} value={item.strategy}>{planLabel(item.strategy)}</option>)}</select></label>}
    </div>
    {plan.strategy !== "baseline" && <p className="carrier-replan-context">
      Сначала обеспечиваются защищённые приоритеты. {plan.strategy === "critical"
        ? "Далее выбирается наибольшая масса к сроку по очереди приоритетов."
        : plan.strategy === "direct_cost" ? "Далее выбираются наименьшие прямые расходы."
        : "Далее выбирается минимум прямых расходов и взвешенных последствий остатка."}
    </p>}
    <div className="carrier-replan-event">
      <Icon name="waves" size={17}/>
      {event ? <><span>Промер · {event.segment} · <strong>{number.format(event.depth_cm)} см</strong></span><span>Доступно с {displayTime(event.known_at)}</span></>
        : <span>Условия на {displayTime(result.preview.as_of)}</span>}
    </div>
    <div className="carrier-replan-outcomes">
      <Outcome label={isOriginal ? whenBefore : "Исходный план"} plan={isOriginal ? beforePlan : after.baseline} unknown={isOriginal ? before.status === "conditional" : showUnknown} target={target}/>
      <Outcome label={isOriginal ? whenAfter : "Перепланирование"} plan={plan} unknown={showUnknown} target={target} highlighted/>
    </div>
    <div className="carrier-replan-disclosures">
      <details className="carrier-replan-disclosure" open>
        <summary><Icon name="ship" size={17}/>Рейсы и партии<span>{plan.moves.length || plan.retained_moves?.length ? [plan.moves.length && `Новые: ${plan.moves.length}`, plan.retained_moves?.length && `Сохранённые: ${plan.retained_moves.length}`].filter(Boolean).join(" · ") : "Без назначений"}</span></summary>
        <AffectedLots before={after.baseline} after={plan} lot={lot} onLot={onLot}/>
        <Assignments plan={plan}/>
      </details>
      <details className="carrier-replan-disclosure">
        <summary><Icon name="coin" size={17}/>Затраты и сравнение политик</summary>
        {!isOriginal && !showUnknown && <ComparePlans columns={[
          { heading: "Исходный план", caption: whenAfter, plan: after.baseline },
          { heading: "Перепланирование", caption: whenAfter, plan },
        ]}/>}
        <p className="carrier-replan-context">Полные затраты включают перевозку и ожидаемые последствия остатка.</p>
        {after.plans.length > 0 && <ComparePlans columns={after.plans.map(option => ({
          heading: planLabel(option.strategy), caption: "Результат политики", plan: option,
        }))}/>}
        {equalVolume.length > 0 && <><h3>Цена при одинаковом объёме · {tonnes(after.comparison_volume_kg ?? null)}</h3>
          <ComparePlans columns={equalVolume.map(option => ({ heading: planLabel(option.strategy), caption: "Одинаковая масса к сроку", plan: option }))}/>
        </>}
        {effect && <p>Расчётный эффект {rub(effect.modeled_effect_rub)} · подтверждённые расходы {effect.confirmed_cost_rub === null ? "не зарегистрированы" : rub(effect.confirmed_cost_rub)}</p>}
        {scenarioWeight > 0 && <ul className="carrier-replan-reasons">{scenarios.map(item => <li key={item.scenario_id}>
          {item.scenario_id} · вес {number.format(100 * item.weight / scenarioWeight)} % · {tonnes(item.delivered_kg)} к сроку · последствия {rub(item.shortfall_cost_rub)}
          {Boolean(item.unconfirmed_kg) && ` · ${tonnes(item.unconfirmed_kg ?? 0)} требуют подтверждения`}
          {" · "}{item.calibration_status}{item.weather_release_id && ` · выпуск ${item.weather_release_id}`}
        </li>)}</ul>}
        <ComparePlans columns={columns}/>
      </details>
      <details className="carrier-replan-disclosure">
        <summary><Icon name="layers" size={17}/>Источники и ограничения по участкам</summary>
        {event && <dl className="carrier-replan-detail">
          <div><dt>Участок</dt><dd>{event.segment}</dd></div>
          {event.validity && <div><dt>Период действия</dt><dd>{displayTime(event.validity.start)} — {displayTime(event.validity.end)}</dd></div>}
          <div><dt>Измерено</dt><dd>{displayTime(event.observed_at)}</dd></div>
          <div><dt>Опубликовано</dt><dd>{displayTime(event.published_at)}</dd></div>
          <div><dt>Срез расчёта</dt><dd>{displayTime(result.preview.as_of)}</dd></div>
        </dl>}
        {event && <p className="carrier-replan-context"><SourceLink source={event.source_ref} label="Источник промера"/>{event.received_at && <> · Запись в журнале {displayTime(event.received_at)}</>}</p>}
        {trips.some(trip => trip.max_kg !== null) && <p className="carrier-replan-context">
          Предел пути по массе указан до учёта грузового объёма и распределения партий.
        </p>}
        {trips.map(trip => <div className="carrier-replan-limit" key={trip.path_id}>
          <p><strong>{trip.label}</strong> · {trip.max_kg === null ? "Предел пути по массе неизвестен" : `Предел пути по массе ${tonnes(trip.max_kg)}`}</p>
          <ul className="carrier-replan-reasons">{trip.reasons.map((reason, index) => <li key={`${reason}-${index}`}>{reason}</li>)}</ul>
          {trip.event_source_ref && <SourceLink source={trip.event_source_ref}/>}
          {Boolean(trip.leg_limits?.length) && <><p>Требуемая глубина и запас для порожнего судна · 0 т</p><LegLimits limits={trip.leg_limits ?? []}/></>}
        </div>)}
        {after.search && <p className="carrier-replan-context">Перебрано вариантов загрузки: {number.format(after.search.enumerated)}. Шаг {number.format(after.search.loading_unit_kg)} кг.</p>}
      </details>
    </div>
  </section>;
}

type CarrierProps = {
  scenarioId: string;
  basin: string;
  point: string;
  pointLabel: string;
  cargo: string;
  asOf: string;
  snapshot: Snapshot | null;
  lot?: string;
  link?: CarrierLink;
  onLot: (lot: string) => void;
  onLink: (link: CarrierLink | undefined) => void;
  onCutoff: (at: string) => void;
  onOverview: () => void;
  onDiagnosis: () => void;
  onAcceptance: (knownAt: string, lot: string) => void;
  onRefresh: () => void;
};

function message(error: unknown) {
  return error instanceof Error ? error.message : "Не удалось завершить операцию.";
}

async function loadRun(runId: string, token: string, signal: AbortSignal, onJob: (job: PlanningJob) => void) {
  const path = encodeURIComponent(runId);
  let job = await carrierRequest<PlanningJob>(`/jobs/${path}`, token, undefined, signal).catch(error => {
    if (error instanceof CarrierRequestError && error.status === 404) return null;
    throw error;
  });
  while (job) {
    onJob(job);
    if (job.status === "failed") throw new Error(job.error || "Расчёт завершился ошибкой.");
    if (job.status === "succeeded") break;
    await new Promise(resolve => setTimeout(resolve, 750));
    signal.throwIfAborted();
    job = await carrierRequest<PlanningJob>(`/jobs/${path}`, token, undefined, signal);
  }
  return carrierRequest<PlanningRun>(`/planning-runs/${path}`, token, undefined, signal);
}

export function CarrierReplan({
  scenarioId, basin, point, pointLabel, cargo, asOf, snapshot, lot, link,
  onLot, onLink, onCutoff, onOverview, onDiagnosis, onAcceptance, onRefresh,
}: CarrierProps) {
  const titleId = useId();
  const isYana = scenarioId === yanaId;
  const [demo, setDemo] = useState<Demo>();
  const [demoError, setDemoError] = useState("");
  const [demoRetry, setDemoRetry] = useState(0);
  const [example, setExample] = useState<Preview>();
  const [exampleStrategy, setExampleStrategy] = useState<PlanKind>("critical");
  const [workStrategy, setWorkStrategy] = useState<PlanKind>("critical");
  const [demoDepth, setDemoDepth] = useState("");
  const [exampleScope, setExampleScope] = useState("");
  const [token, setToken] = useState(readCarrierToken);
  const [keyDraft, setKeyDraft] = useState("");
  const [working, setWorking] = useState<PlanningRun>();
  const [savedDecision, setSavedDecision] = useState<Decision>();
  const [execution, setExecution] = useState<{ decisionId: string; asOf: string; items: Acceptance[] }>();
  const [reload, setReload] = useState(0);
  const [receiptNumber, setReceiptNumber] = useState(0);
  const [job, setJob] = useState<PlanningJob>();
  const [readError, setReadError] = useState<{ id: string; message: string }>();
  const [executionError, setExecutionError] = useState<{ id: string; asOf: string; message: string }>();
  const [busy, setBusy] = useState<"demo" | "calculate" | "decision" | "acceptance">();
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const mutation = useRef<AbortController | null>(null);
  const linkedRunId = link?.runId;
  const linkedSnapshotId = link?.snapshotId;
  const linkedDecisionId = link?.decisionId;
  const decision = token && savedDecision?.id === linkedDecisionId ? savedDecision : undefined;
  const run = token && working?.id === linkedRunId ? working : undefined;
  const facts = execution?.decisionId === linkedDecisionId && execution?.asOf === asOf ? execution.items : undefined;
  const executionFailure = executionError?.id === linkedDecisionId && executionError?.asOf === asOf ? executionError.message : undefined;
  const linkedRecordId = linkedRunId ?? linkedSnapshotId;
  const resolving = Boolean(token && link && !run && readError?.id !== linkedRecordId);
  const previewAtCutoff = demo ? Date.parse(demo.observation.known_at) <= Date.parse(asOf) : false;
  const canCalculate = Boolean(snapshot && (!isYana || snapshot.allocation)
    && snapshot.lot_states?.some(row => row.point === point && row.cargo === cargo));
  const scope = `${scenarioId}/${point}/${cargo}/${asOf}`;
  const showExample = exampleScope === scope;
  const displayExample = isYana && !linkedDecisionId && (showExample || !link && Date.parse(demo?.as_of ?? "") === Date.parse(asOf));
  const preview = displayExample ? example : run?.preview;
  const runAtCutoff = run && Date.parse(run.preview.as_of) === Date.parse(asOf);
  const selectedStrategy = preview === run?.preview ? decision?.strategy ?? workStrategy : exampleStrategy;
  const plan = preview && (selectedPlan(preview.after, selectedStrategy) ?? preview.after.plans[0] ?? preview.after.baseline);
  const lotsForAcceptance = decision?.plan.rows.filter(row =>
    decision.plan.moves.some(move => move.assignments.some(assignment => assignment.lot === row.lot && assignment.kg > 0))) ?? [];
  const focusedLot = lot ?? (snapshot ? selectedLotState(snapshot)?.lot_id : undefined);
  const selectedLot = focusedLot ? lotsForAcceptance.find(row => row.lot === focusedLot) : undefined;

  useEffect(() => {
    if (!isYana) return;
    const controller = new AbortController();
    carrierRequest<Demo>("/demo", undefined, undefined, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setDemo(result);
      setDemoDepth(String(result.observation.depth_cm));
      setExample(result.preview);
    }).catch(error => {
      if (!controller.signal.aborted) setDemoError(message(error));
    });
    return () => controller.abort();
  }, [demoRetry, isYana]);

  useEffect(() => () => {
    mutation.current?.abort();
    mutation.current = null;
  }, [scenarioId, point, cargo, asOf]);

  useEffect(() => {
    if (!token || !link || link.runId) return;
    const controller = new AbortController();
    setReadError(undefined);
    getStoredReplay(link, token, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      if (result.decision?.scenario_id && result.decision.scenario_id !== scenarioId) {
        throw new Error("Ссылка указывает на решение из другого коридора.");
      }
      setWorking(result.run);
      if (result.decision) setSavedDecision(result.decision);
      onLink({ ...link, runId: result.run.id, decisionId: result.decision?.id });
    }).catch(error => {
      if (!controller.signal.aborted) setReadError({ id: link.snapshotId, message: message(error) });
    });
    return () => controller.abort();
  }, [link, onLink, reload, scenarioId, token]);

  useEffect(() => {
    if (!token || !linkedRunId || !linkedSnapshotId) return;
    const controller = new AbortController();
    const { signal } = controller;
    setReadError(undefined);
    const readRun = loadRun(linkedRunId, token, signal, setJob).then(result => {
      if (result.snapshot_id !== linkedSnapshotId) throw new Error("Ссылка указывает на другой снимок расчёта.");
      if (!signal.aborted) setWorking(result);
    });
    const readDecision = linkedDecisionId
      ? carrierRequest<Decision>(`/decisions/${encodeURIComponent(linkedDecisionId)}`, token, undefined, signal).then(result => {
        if (result.planning_run_id !== linkedRunId || result.snapshot_id !== linkedSnapshotId
          || result.scenario_id && result.scenario_id !== scenarioId) {
          throw new Error("Ссылка указывает на решение из другого расчёта.");
        }
        if (!signal.aborted) setSavedDecision(result);
      }) : Promise.resolve();
    Promise.all([readRun, readDecision]).catch(error => {
      if (!signal.aborted) setReadError({ id: linkedRunId, message: message(error) });
    });
    return () => controller.abort();
  }, [token, linkedRunId, linkedSnapshotId, linkedDecisionId, scenarioId, reload]);

  useEffect(() => {
    if (!token || !decision?.id) return;
    const controller = new AbortController();
    const decisionId = decision.id;
    const filters = new URLSearchParams({ as_of: asOf });
    setExecutionError(undefined);
    carrierRequest<Acceptance[]>(`/decisions/${encodeURIComponent(decisionId)}/executions?${filters}`, token, undefined, controller.signal).then(items => {
      if (!controller.signal.aborted) setExecution({ decisionId, asOf, items });
    }).catch(error => {
      if (!controller.signal.aborted) setExecutionError({ id: decisionId, asOf, message: message(error) });
    });
    return () => controller.abort();
  }, [asOf, decision?.id, reload, token]);

  async function perform(action: NonNullable<typeof busy>, request: (signal: AbortSignal) => Promise<void>) {
    if (mutation.current) return;
    const controller = new AbortController();
    mutation.current = controller;
    setBusy(action);
    setError("");
    setStatus("");
    try {
      await request(controller.signal);
    } catch (failure) {
      if (!controller.signal.aborted) {
        setError(message(failure));
        if (action === "acceptance" && failure instanceof CarrierRequestError) {
          setReload(i => i + 1);
          onRefresh();
        }
      }
    } finally {
      if (mutation.current === controller) mutation.current = null;
      if (!controller.signal.aborted || mutation.current === null) setBusy(undefined);
    }
  }

  function runDemo(depth_cm: number) {
    if (!demo) return;
    void perform("demo", async signal => {
      const filters = new URLSearchParams({ as_of: demo.as_of, reference: "true" });
      const result = await carrierRequest<Preview>(`/preview?${filters}`, undefined, { ...demo.observation, depth_cm }, signal);
      setExample(result);
      setExampleStrategy("critical");
      setExampleScope(scope);
    });
  }

  function calculate(observation?: ManualSoundingInput) {
    if (!token || !canCalculate) return;
    void perform("calculate", async signal => {
      if (observation && Date.parse(observation.known_at) > Date.parse(asOf)) {
        throw new Error("Этот промер станет доступен после выбранного среза. Выберите более позднее время.");
      }
      if (observation) await carrierRequest("/events", token, observation, signal);
      const saved = await carrierRequest<{ id: string }>("/snapshots", token, { scenario_id: scenarioId, point, cargo, as_of: asOf }, signal);
      const job = await carrierRequest<PlanningJob>("/jobs", token, { snapshot_id: saved.id }, signal);
      setJob(job);
      setWorkStrategy("critical");
      setExampleScope("");
      const previousDecision = link?.decisionId && link.runId
        ? { snapshotId: link.snapshotId, runId: link.runId, decisionId: link.decisionId }
        : link?.previousDecision;
      onLink({ snapshotId: saved.id, runId: job.id, previousDecision });
      setReload(value => value + 1);
    });
  }

  function retryCalculation() {
    if (!linkedRunId || !token) return;
    void perform("calculate", async signal => {
      const updated = await carrierRequest<PlanningJob>(`/jobs/${encodeURIComponent(linkedRunId)}/retry`, token, {}, signal);
      setJob(updated);
      setReload(value => value + 1);
    });
  }

  function recordDecision(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!link || !run || !runAtCutoff || !plan || preview !== run.preview || decision || !token) return;
    const reason = value(new FormData(event.currentTarget), "reason");
    void perform("decision", async signal => {
      if (!reason) throw new Error("Укажите причину решения.");
      const saved = await carrierRequest<Decision>("/decisions", token, { planning_run_id: run.id, strategy: plan.strategy, reason }, signal);
      setSavedDecision(saved);
      onLink({ ...link, decisionId: saved.id });
      setStatus("Решение сохранено. Ресурсы забронированы.");
    });
  }

  function recordAcceptance(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!decision || !token || !selectedLot || !facts) return;
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    void perform("acceptance", async signal => {
      const accepted_kg = Number(value(form, "accepted_kg"));
      if (!Number.isSafeInteger(accepted_kg) || accepted_kg <= 0) throw new Error("Укажите принятую массу в килограммах.");
      const recipient = snapshot?.lot_states?.find(row => row.lot_id === selectedLot.lot)?.point;
      const fact = await carrierRequest<Acceptance>("/execution-events", token, {
        decision_id: decision.id, lot_id: selectedLot.lot, accepted_kg, kind: "final", node: recipient,
        ...sourceDates(form, "occurred_at"),
      }, signal);
      const updatedAsOf = Date.parse(fact.known_at) > Date.parse(asOf) ? fact.known_at : asOf;
      setExecution({ decisionId: decision.id, asOf: updatedAsOf, items: [...facts.filter(item => item.id !== fact.id), fact] });
      setReload(i => i + 1);
      setReceiptNumber(i => i + 1);
      onAcceptance(fact.known_at, fact.lot_id);
      setStatus("Конечная приёмка записана. Обновлён факт исполнения.");
    });
  }

  return <section className="carrier-replan" id="carrier-replan" aria-labelledby={titleId}>
    <header className="carrier-replan-head">
      <div>
        <h1 id={titleId} tabIndex={-1}>Перепланирование рейса</h1>
        <p className="carrier-replan-territory"><Icon name="route" size={16}/>{basin} · {pointLabel} · {stamp(asOf)}</p>
      </div>
      <button className="small-button" type="button" onClick={onDiagnosis}>Лента и первый сигнал<Icon name="right" size={14}/></button>
    </header>
    {snapshot && <LotExecution snapshot={snapshot} selectedLot={lot} onLot={onLot}/>}
    {snapshot?.risk && !run && <section className="panel carrier-replan-card" aria-label="Сигнал по исходной поставке">
      <h2>Риск по исходной поставке</h2>
      <p>{snapshot.risk.shortfall_kg === null ? "Объём под риском неизвестен." : `Под риском к сроку ${tonnes(snapshot.risk.shortfall_kg)}.`}
        {snapshot.risk.latest_start && <> Рубеж мобилизации {displayTime(snapshot.risk.latest_start)}.</>}</p>
      {snapshot.risk.missing.length > 0 && <details className="carrier-replan-disclosure">
        <summary>Какие данные нужны</summary>
        <ul className="carrier-replan-reasons">{snapshot.risk.missing.map(item => {
          const [route, ...reason] = item.split(" · ");
          const label = snapshot.risk?.options.find(option => option.id === route)?.label
            ?? snapshot.contingency?.candidates.find(candidate => candidate.path_id === route)?.label ?? route;
          return <li key={item}>{[label, ...reason].join(" · ")}</li>;
        })}</ul>
      </details>}
      <RiskEvidence items={snapshot.evidence} sources={snapshot.risk.source_refs}/>
    </section>}
    {status && <p className="carrier-replan-status" role="status">{status}</p>}
    {error && <p className="inline-error" role="alert">{error}</p>}
    <section className="panel carrier-replan-card carrier-replan-auth" aria-label="Расчёт на выбранном срезе">
      <h2>{decision ? "Решение диспетчера" : "Расчёт на выбранном срезе"}</h2>
      {snapshot && !canCalculate && <p className="carrier-replan-context">На этот срез нет манифеста общего рейса для выбранного получателя и груза.</p>}
      {!token ? <form className="carrier-replan-links" onSubmit={event => {
        event.preventDefault();
        if (!keyDraft.trim()) return;
        saveCarrierToken(keyDraft.trim());
        setToken(keyDraft.trim());
        setKeyDraft("");
      }}>
        <label className="carrier-replan-field">Ключ локального пилота<input type="password" autoComplete="off" required value={keyDraft} onChange={event => setKeyDraft(event.target.value)}/></label>
        <button className="button primary" type="submit">{link ? "Открыть сохранённую запись" : "Открыть журнал"}</button>
      </form> : <div className="carrier-replan-links">
        {!decision && <button className="button primary" type="button" disabled={Boolean(busy) || resolving || !canCalculate} onClick={() => calculate()}>{busy === "calculate" ? "Фиксация снимка…" : "Рассчитать по доступным данным"}</button>}
        {decision && <a className="small-button" href="#carrier-acceptance">К актам приёмки<Icon name="right" size={14}/></a>}
        {decision && <button className="small-button" type="button" disabled={Boolean(busy)} onClick={onOverview}>К обзору исполнения<Icon name="right" size={14}/></button>}
        {decision && link?.live && <>
          <button className="small-button" type="button" disabled={Boolean(busy) || !canCalculate} onClick={() => calculate()}>Рассчитать на выбранном срезе</button>
          <button className="small-button" type="button" disabled={Boolean(busy)} onClick={() => {
            onCutoff(decision.as_of);
            onLink({ ...link, live: false });
          }}>Вернуться к срезу решения</button>
        </>}
        <button className="small-button" type="button" disabled={Boolean(busy)} onClick={() => {
          saveCarrierToken("");
          setToken("");
          setWorking(undefined);
          setSavedDecision(undefined);
          setExecution(undefined);
          setReadError(undefined);
        }}>Закрыть доступ</button>
      </div>}
      {token && canCalculate && (!isYana || demo || demoError) && <ManualSoundingForm
        key={`${scenarioId}/${asOf}`}
        scenarioId={scenarioId} asOf={asOf}
        demo={isYana && Date.parse(demo?.as_of ?? "") === Date.parse(asOf) ? demo?.observation : undefined}
        disabled={Boolean(busy) || resolving} onSubmit={calculate} onError={setError}/>}
      {resolving && <p className="carrier-replan-context" role="status">{job?.id === linkedRunId && job?.status === "queued" ? "Расчёт в очереди…" : "Загрузка расчёта…"}</p>}
      {readError?.id === linkedRecordId && readError && <p role="alert" className="inline-error">{readError.message} {job?.id === linkedRunId && job?.status === "failed"
        ? <button type="button" className="small-button" disabled={Boolean(busy)} onClick={retryCalculation}>Повторить расчёт на этом снимке</button>
        : <button type="button" className="small-button" onClick={() => setReload(value => value + 1)}>Повторить загрузку</button>}</p>}
      {job?.id === linkedRunId && job?.status === "succeeded" && job.error && <p>Причина предыдущего сбоя: {job.error}</p>}
      {decision && <p className="carrier-replan-context"><strong>{planLabel(decision.strategy)}</strong> · {decision.reason} · срез {stamp(decision.as_of)}</p>}
      {link?.previousDecision && <a className="small-button" href={decisionUrl(link.previousDecision, scenarioId, asOf, point, cargo, lot)}>Открыть предыдущее решение и акты</a>}
      {link && <details className="carrier-replan-disclosure carrier-replan-identifiers">
        <summary>Зафиксированный снимок и расчёт</summary>
        <dl className="carrier-replan-detail">
          <div><dt>Снимок</dt><dd><code>{link.snapshotId}</code></dd></div>
          <div><dt>Расчёт</dt><dd><code>{link.runId}</code></dd></div>
          {linkedDecisionId && <div><dt>Решение</dt><dd><code>{linkedDecisionId}</code></dd></div>}
        </dl>
      </details>}
    </section>
    {isYana && demo && <details className="panel carrier-replan-card carrier-replan-disclosure">
      <summary><Icon name="waves" size={17}/>Учебная проверка промера<span>{stamp(demo.as_of)}</span></summary>
      <p className="carrier-replan-context">Проверьте чувствительность к глубине на учебном срезе {stamp(demo.as_of)}.</p>
      {!previewAtCutoff && <button className="small-button" type="button" onClick={() => onCutoff(demo.as_of)}>Открыть учебный срез</button>}
      <form className="carrier-replan-demo" onSubmit={event => { event.preventDefault(); runDemo(Number(demoDepth)); }}>
        <label className="carrier-replan-field">Глубина, см<input type="number" min="0" max="1000" step="any" required value={demoDepth} disabled={Boolean(busy)} onChange={event => setDemoDepth(event.target.value)}/></label>
        <button className="carrier-replan-preset" type="button" disabled={Boolean(busy)} onClick={() => {
          const nextDepth = demoDepth === "93" ? demo.observation.depth_cm : 93;
          setDemoDepth(String(nextDepth));
          runDemo(nextDepth);
        }}>{demoDepth === "93" ? `Вернуть ${number.format(demo.observation.depth_cm)} см` : "Проверить 93 см"}</button>
        <button className="button primary" type="submit" disabled={Boolean(busy)}>{busy === "demo" ? "Расчёт…" : "Проверить глубину"}<Icon name="arrow" size={17}/></button>
        {showExample && run && <button type="button" className="small-button" onClick={() => setExampleScope("")}>Вернуться к сохранённому расчёту</button>}
      </form>
    </details>}
    {demoError && <div className="panel carrier-replan-card"><p role="alert">{demoError}</p><button className="small-button" type="button" onClick={() => { setDemoError(""); setDemoRetry(i => i + 1); }}>Повторить загрузку</button></div>}
    {displayExample && preview && <p className="carrier-replan-context">Учебный расчёт · {stamp(preview.as_of)}</p>}
    {preview && plan && <Comparison result={{ preview }} plan={plan} lot={lot} onLot={onLot}
      onStrategy={preview === run?.preview ? setWorkStrategy : setExampleStrategy}
      canChoose={!busy && (preview !== run?.preview || !decision)}/>}
    {!isYana && !preview && !link && <Contingency value={snapshot?.contingency}/>}
    {run && plan && preview === run.preview && !linkedDecisionId && <section className="panel carrier-replan-card" aria-label="Подтверждение плана">
      <h2>Подтвердить вариант</h2>
      <form onSubmit={recordDecision}>
        <fieldset className="carrier-replan-form" disabled={Boolean(busy) || !token || !plan.moves.length || !runAtCutoff}>
          <label className="carrier-replan-field carrier-replan-wide">Причина решения<textarea name="reason" maxLength={1000} rows={2} required/></label>
          <div className="carrier-replan-actions carrier-replan-wide">
            <button className="button primary" type="submit">{busy === "decision" ? "Сохранение…" : "Подтвердить и забронировать"}</button>
            <span className="carrier-replan-status">{planLabel(plan.strategy)}</span>
          </div>
        </fieldset>
      </form>
      {!runAtCutoff ? <p className="carrier-replan-context">Этот расчёт выполнен на срезе {stamp(run.preview.as_of)}. Для нового времени запустите расчёт ещё раз.</p>
        : !plan.moves.length && <p className="carrier-replan-context">Для бронирования требуется допустимый рейс.</p>}
    </section>}
    {decision && <section id="carrier-acceptance" className="panel carrier-replan-card carrier-replan-auth" aria-label="Конечная приёмка" tabIndex={-1}>
      <h2>Конечная приёмка</h2>
      {executionFailure ? <p role="alert" className="inline-error">{executionFailure} <button type="button" className="small-button" onClick={() => setReload(value => value + 1)}>Повторить загрузку</button></p>
        : !facts ? <p className="muted" role="status">Загрузка актов…</p>
        : selectedLot ? <form onSubmit={recordAcceptance}>
          <fieldset className="carrier-replan-form" disabled={Boolean(busy)}>
            <label className="carrier-replan-field">Партия<select name="lot_id" value={selectedLot.lot} onChange={event => onLot(event.target.value)}>{lotsForAcceptance.map(row => <option value={row.lot} key={row.lot}>{row.cargo_label}</option>)}</select></label>
            <ReceiptFields key={`${decision.id}/${asOf}/${selectedLot.lot}/${receiptNumber}`} decision={decision} lotId={selectedLot.lot} token={token}
              asOf={asOf} saving={busy === "acceptance"} refresh={reload}/>
          </fieldset>
        </form> : <p className="carrier-replan-status">{focusedLot && !lotsForAcceptance.some(row => row.lot === focusedLot)
          ? "В сохранённом решении для выбранной партии нет назначенного объёма."
          : !lotsForAcceptance.length ? "Весь объём назначений принят." : "Объём по выбранной партии принят. Для записи выберите партию с остатком."}</p>}
      {Boolean(facts?.length) && <ul className="carrier-replan-facts" aria-label="Операции по решению">{facts?.map(fact => <li key={fact.id}>
        {decision.plan.rows.find(row => row.lot === fact.lot_id)?.cargo_label ?? fact.lot_id} · <strong>{tonnes(fact.accepted_kg)}</strong>
        {" · "}{fact.kind === "transfer" ? "Перевалка" : fact.kind === "arrival" ? "Прибытие" : "Конечная приёмка"} {displayTime(fact.occurred_at)}
        {fact.node && ` · ${nodeLabel(fact.node, snapshot?.points)}`} · известно {displayTime(fact.known_at)} · <SourceLink source={fact.source_ref} label="Документ"/>
      </li>)}</ul>}
    </section>}
  </section>;
}
