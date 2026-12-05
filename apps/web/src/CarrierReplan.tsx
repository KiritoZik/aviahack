import { useId, useRef, useState, type FormEvent } from "react";
import { SourceLink } from "./Forecast";
import { Icon } from "./icons";
import { number, rub, stamp, tonnes } from "./presentation";
import "./carrier-replan.css";

const carrierPlanLabels = {
  critical: "Приоритет критических грузов",
  direct_cost: "Минимум прямых затрат",
  total_cost: "Минимум полной стоимости",
  baseline: "Исходный план",
};
type PlanKind = keyof typeof carrierPlanLabels;

interface ObservationInput {
  observed_at: string;
  published_at: string;
  known_at: string;
  source_ref: string;
  depth_cm: number;
}

interface CarrierEvent extends ObservationInput {
  id: string;
  segment: string;
  origin_class: "synthetic";
  availability_basis: "replay_clock";
  received_at: string | null;
}

interface Lot {
  lot: string;
  cargo_label: string;
  priority: number;
  requested_kg: number;
  delivered_kg: number;
  remaining_kg: number;
  reasons: string[];
}

interface Move {
  path_id: string;
  label: string;
  resource_id: string;
  kg: number;
  draft_cm: number;
  latest_start: string;
  acceptance_at: string;
  assignments: { lot: string; kg: number }[];
}

interface Plan {
  strategy: PlanKind;
  rows: Lot[];
  moves: Move[];
  delivered_kg: number;
  critical_shortfall_kg: number;
  direct_cost_rub: number;
  total_cost_rub: number;
  latest_start: string | null;
}

interface Calculation {
  as_of: string;
  status: "proposal" | "partial" | "conditional" | "closed" | "fulfilled";
  baseline: Plan;
  plans: Plan[];
  trips: { path_id: string; label: string; max_kg: number | null; depth_cm: number | null; event_source_ref: string | null; reasons: string[] }[];
}

interface Preview {
  as_of: string;
  event: CarrierEvent | null;
  before: Calculation;
  after: Calculation;
}

interface PlanningRun {
  id: string;
  snapshot_id: string;
  preview: Preview;
}

interface Demo {
  label: string;
  as_of: string;
  observation: ObservationInput;
  preview: Preview;
}

interface Decision {
  id: string;
  strategy: PlanKind;
  reason: string;
  plan: Plan;
}

interface Acceptance {
  id: string;
  lot_id: string;
  accepted_kg: number;
  occurred_at: string;
  known_at: string;
  source_ref: string;
}

type WorkingResult = { preview: Preview; runId?: string; title?: string };
type Busy = "demo" | "calculate" | "decision" | "acceptance";

const endpoint = "/api/v1/carrier";
const errorMessages: Record<number, string> = {
  401: "Проверьте ключ локального пилота.",
  403: "Для этой операции нужен ключ локального пилота.",
  404: "Расчёт или запись не найдены.",
  409: "Данные изменились или запись уже существует. Проверьте текущий расчёт.",
  422: "Сервер отклонил введённые данные. Проверьте даты, источник и значения.",
  503: "Сервис перепланирования недоступен. Повторите попытку.",
};

async function carrierRequest<T>(path: string, token?: string, body?: object): Promise<T> {
  const response = await fetch(`${endpoint}${path}`, {
    method: body ? "POST" : "GET",
    headers: {
      ...(token && { Authorization: `Bearer ${token}` }),
      ...(body && { "Content-Type": "application/json" }),
    },
    body: body && JSON.stringify(body),
    cache: "no-store",
  }).catch(() => { throw new Error("Не удалось соединиться с сервисом перепланирования."); });
  if (!response.ok) throw new Error(errorMessages[response.status] ?? "Не удалось выполнить запрос. Повторите попытку.");
  return response.json();
}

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

function SourceFields({ observation }: { observation?: boolean }) {
  return <>
    <label className="carrier-replan-field">{observation ? "Время промера, UTC" : "Время приёмки, UTC"}<input name={observation ? "observed_at" : "occurred_at"} type="datetime-local" step="1" required/></label>
    <label className="carrier-replan-field">Опубликовано, UTC<input name="published_at" type="datetime-local" step="1" required/></label>
    <label className="carrier-replan-field">Доступно с, UTC<input name="known_at" type="datetime-local" step="1" required/></label>
    <label className="carrier-replan-field">{observation ? "Источник промера" : "Источник или номер акта"}<input name="source_ref" maxLength={500} required/></label>
  </>;
}

function displayTime(time: string | null) {
  return time ? <time dateTime={time}>{stamp(time)}</time> : "Нет даты";
}

const metrics = [
  { label: "Масса к сроку", value: (plan: Plan) => tonnes(plan.delivered_kg) },
  { label: "Дефицит I категории", value: (plan: Plan) => tonnes(plan.critical_shortfall_kg) },
  { label: "Остаток II категории", value: (plan: Plan) => tonnes(plan.rows.filter(row => row.priority === 2).reduce((sum, row) => sum + row.remaining_kg, 0)) },
  { label: "Прямые затраты", value: (plan: Plan) => rub(plan.direct_cost_rub) },
  { label: "Полные затраты", value: (plan: Plan) => rub(plan.total_cost_rub) },
  { label: "Крайний старт", value: (plan: Plan) => displayTime(plan.latest_start) },
];

type PlanColumn = { heading: string; caption: string; plan?: Plan };

function ComparePlans({ columns }: { columns: PlanColumn[] }) {
  return <table className="carrier-replan-comparison" aria-label="Сравнение планов общей загрузки">
    <thead><tr><th scope="col">Показатель</th>{columns.map(column => <th scope="col" key={column.heading + column.caption}>{column.heading}<small>{column.caption}</small></th>)}</tr></thead>
    <tbody>{metrics.map(metric => <tr key={metric.label}><th scope="row">{metric.label}</th>{columns.map(column => <td key={column.heading + column.caption}>{column.plan ? metric.value(column.plan) : "Нет расчёта"}</td>)}</tr>)}</tbody>
  </table>;
}

function routeAssignments(plan: Plan, lot: string) {
  return plan.moves.flatMap(move => move.assignments.filter(assignment => assignment.lot === lot).map(assignment => `${move.path_id}:${assignment.kg}`)).sort().join("/");
}

function AffectedLots({ before, baseline, after }: { before?: Plan; baseline: Plan; after: Plan }) {
  const prior = new Map(before?.rows.map(row => [row.lot, row]));
  const original = new Map(baseline.rows.map(row => [row.lot, row]));
  const affected = after.rows.filter(row => prior.get(row.lot)?.delivered_kg !== row.delivered_kg
    || original.get(row.lot)?.delivered_kg !== row.delivered_kg
    || (before && routeAssignments(before, row.lot) !== routeAssignments(after, row.lot)) || row.reasons.length > 0);
  return <>
    <h3>Затронутые партии</h3>
    {affected.length > 0 ? <ul className="carrier-replan-parties">
      {affected.map(row => <li className="carrier-replan-party" key={row.lot}>
        <header><strong>{row.cargo_label}</strong><span className="badge neutral">Приоритет {row.priority}</span></header>
        <dl className="carrier-replan-detail">
          <div><dt>Запрос</dt><dd>{tonnes(row.requested_kg)}</dd></div>
          <div><dt>Остаток</dt><dd>{tonnes(row.remaining_kg)}</dd></div>
          <div><dt>До промера</dt><dd>{tonnes(prior.get(row.lot)?.delivered_kg ?? null)}</dd></div>
          {after.strategy !== "baseline" && <div><dt>Исходный после промера</dt><dd>{tonnes(original.get(row.lot)?.delivered_kg ?? null)}</dd></div>}
          <div><dt>{after.strategy === "baseline" ? "После промера" : "По выбранной политике"}</dt><dd>{tonnes(row.delivered_kg)}</dd></div>
        </dl>
        {row.reasons.length > 0 && <ul className="carrier-replan-reasons">{row.reasons.map((reason, index) => <li key={`${reason}-${index}`}>{reason}</li>)}</ul>}
      </li>)}
    </ul> : <p className="carrier-replan-status">Распределение по партиям сохранилось.</p>}
  </>;
}

function planLabel(strategy: PlanKind) {
  return carrierPlanLabels[strategy];
}

function Assignments({ plan }: { plan: Plan }) {
  if (plan.moves.length === 0) return <p className="carrier-replan-status">Подтверждённых назначений нет.</p>;
  const names = new Map(plan.rows.map(row => [row.lot, row.cargo_label]));
  return <ul className="carrier-replan-parties">
    {plan.moves.map(move => <li className="carrier-replan-party" key={move.path_id}>
      <header><strong>{move.label}</strong><span className="badge neutral">{tonnes(move.kg)}</span></header>
      <p className="carrier-replan-context">Борт {move.resource_id}</p>
      <dl className="carrier-replan-detail">
        <div><dt>Осадка</dt><dd>{number.format(move.draft_cm)} см</dd></div>
        <div><dt>Приёмка</dt><dd>{displayTime(move.acceptance_at)}</dd></div>
        <div><dt>Крайний старт</dt><dd>{displayTime(move.latest_start)}</dd></div>
      </dl>
      <ul className="carrier-replan-reasons">{move.assignments.map(item => <li key={item.lot}>{names.get(item.lot) ?? item.lot} · {tonnes(item.kg)}</li>)}</ul>
    </li>)}
  </ul>;
}

function Comparison({ result, plan, onStrategy, canChoose }: { result: WorkingResult; plan: Plan; onStrategy: (strategy: PlanKind) => void; canChoose: boolean }) {
  const titleId = useId();
  const { event, before, after } = result.preview;
  const reasons = after.trips.filter(trip => trip.reasons.length > 0);
  const previous = before.trips.find(trip => trip.depth_cm !== null && trip.event_source_ref !== null);
  const beforePlan = plan.strategy === "baseline" ? before.baseline : before.plans.find(item => item.strategy === plan.strategy);
  const columns = [
    { heading: "До промера", caption: plan.strategy === "baseline" ? "Исходный план" : "Выбранная политика", plan: beforePlan },
    { heading: "После промера", caption: "Исходный план", plan: after.baseline },
  ];
  if (plan.strategy !== "baseline") columns.push({ heading: "После промера", caption: "Выбранная политика", plan });
  return <section className="panel carrier-replan-card" aria-labelledby={titleId}>
    <div className="carrier-replan-card-head">
      <div><h2 id={titleId}>Сравнение до и после</h2>{event && <p className="carrier-replan-context">{event.segment}</p>}</div>
      <span className="badge neutral">Учебная логистика</span>
    </div>
    {event ? <>
      <dl className="carrier-replan-signal">
        <div><dt>{result.runId ? "Введённый промер" : "Учебный промер"}</dt><dd className="carrier-replan-depth">{previous?.depth_cm != null && <small>{number.format(previous.depth_cm)} → </small>}{number.format(event.depth_cm)} см</dd></div>
        <div><dt>Измерено</dt><dd>{displayTime(event.observed_at)}</dd></div>
        <div><dt>Доступно для расчёта</dt><dd>{displayTime(event.known_at)}</dd></div>
      </dl>
      <p className="carrier-replan-sources">Опубликовано {displayTime(event.published_at)} · <SourceLink source={event.source_ref} label="Источник промера"/></p>
      {event.received_at && <p className="carrier-replan-context">Записано {displayTime(event.received_at)}. В расчёте используются даты учебного повтора.</p>}
    </> : <p className="carrier-replan-status">К срезу новый промер недоступен.</p>}
    <p className="carrier-replan-context">{result.title && `${result.title} · `}Срез расчёта {displayTime(result.preview.as_of)}</p>
    {after.status === "conditional" && <p className="carrier-replan-status">Для части рейсов условия требуют подтверждения. В таблице приведены объёмы по проверенным назначениям.</p>}
    {after.plans.length > 0 && <div className="segmented carrier-replan-strategies" role="group" aria-label="Цель перепланирования">
      {[...after.plans, after.baseline].map(item => <button key={item.strategy} type="button" aria-pressed={plan.strategy === item.strategy} disabled={!canChoose} onClick={() => onStrategy(item.strategy)}>{planLabel(item.strategy)}</button>)}
    </div>}
    <ComparePlans columns={columns}/>
    <p className="carrier-replan-context">Полные затраты включают расчётную стоимость дефицита.</p>
    <AffectedLots before={beforePlan} baseline={after.baseline} after={plan}/>
    <h3>Назначения по бортам и партиям</h3>
    <Assignments plan={plan}/>
    {columns.slice(0, -1).map(column => column.plan && <details className="detail" key={column.heading + column.caption}>
      <summary>{column.heading} · {column.caption.toLowerCase()}</summary>
      <Assignments plan={column.plan}/>
    </details>)}
    {reasons.length > 0 && <details className="detail">
      <summary>Ограничения рейсов</summary>
      {reasons.map(trip => <div key={trip.path_id}>
        <p><strong>{trip.label}</strong> · {trip.max_kg === null ? "Грузоподъёмность неизвестна" : `Доступно ${tonnes(trip.max_kg)}`}</p>
        <ul className="carrier-replan-reasons">{trip.reasons.map((reason, index) => <li key={`${reason}-${index}`}>{reason}</li>)}</ul>
      </div>)}
    </details>}
  </section>;
}

export function CarrierReplan() {
  const titleId = useId();
  const [result, setResult] = useState<WorkingResult>();
  const [strategy, setStrategy] = useState<PlanKind>("critical");
  const [demoDepth, setDemoDepth] = useState("104");
  const [token, setToken] = useState("");
  const [decision, setDecision] = useState<Decision>();
  const [facts, setFacts] = useState<Acceptance[]>([]);
  const [busy, setBusy] = useState<Busy>();
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const pending = useRef<{ fingerprint: string; eventId?: string; snapshotId?: string } | undefined>(undefined);
  const current = result?.preview.after;
  const plan = strategy === "baseline" ? current?.baseline
    : current?.plans.find(plan => plan.strategy === strategy) ?? current?.plans[0] ?? current?.baseline;
  const decidedPlan = decision?.plan;
  const lotsForAcceptance = decidedPlan?.rows.filter(row => row.delivered_kg > facts.reduce((sum, fact) => sum + (fact.lot_id === row.lot ? fact.accepted_kg : 0), 0)) ?? [];

  function showResult(next: WorkingResult) {
    setResult(next);
    setStrategy("critical");
    setDecision(undefined);
    setFacts([]);
  }

  async function perform(action: Busy, request: () => Promise<void>) {
    if (busy) return;
    setBusy(action);
    setError("");
    setStatus("");
    try {
      await request();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Не удалось завершить операцию.");
    } finally {
      setBusy(undefined);
    }
  }

  function runDemo(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void perform("demo", async () => {
      const demo = await carrierRequest<Demo>("/demo");
      const { observed_at, published_at, known_at, source_ref } = demo.observation;
      const depth_cm = Number(demoDepth);
      const filters = new URLSearchParams({ as_of: demo.as_of });
      const preview = depth_cm === demo.observation.depth_cm ? demo.preview
        : await carrierRequest<Preview>(`/preview?${filters}`, undefined, { observed_at, published_at, known_at, source_ref, depth_cm });
      showResult({ title: demo.label, preview });
      setStatus("Учебный пересчёт готов.");
    });
  }

  function recordObservation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void perform("calculate", async () => {
      const { occurred_at: observed_at, ...source } = sourceDates(form, "observed_at");
      const depth_cm = Number(value(form, "depth_cm"));
      if (!value(form, "depth_cm") || !Number.isFinite(depth_cm) || depth_cm < 0 || !token.trim()) throw new Error("Укажите глубину в сантиметрах и ключ локального пилота.");
      const observation: ObservationInput = { observed_at, ...source, depth_cm };
      const fingerprint = JSON.stringify(observation);
      const request = pending.current?.fingerprint === fingerprint ? pending.current : { fingerprint };
      pending.current = request;
      const key = token.trim();
      request.eventId ??= (await carrierRequest<{ id: string }>("/events", key, observation)).id;
      request.snapshotId ??= (await carrierRequest<{ id: string }>("/snapshots", key, { as_of: observation.known_at, event_id: request.eventId })).id;
      const run = await carrierRequest<PlanningRun>("/planning-runs", key, { snapshot_id: request.snapshotId });
      showResult({ preview: run.preview, runId: run.id });
      pending.current = undefined;
      setStatus("Промер записан. Выберите вариант и зафиксируйте решение.");
    });
  }

  function recordDecision(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!result?.runId || !plan || !token.trim() || decision) return;
    const reason = value(new FormData(event.currentTarget), "reason");
    const planning_run_id = result.runId;
    void perform("decision", async () => {
      if (!reason) throw new Error("Укажите причину решения.");
      const saved = await carrierRequest<Decision>("/decisions", token.trim(), { planning_run_id, strategy: plan.strategy, reason });
      setDecision(saved);
      setStatus("Решение записано.");
    });
  }

  function recordAcceptance(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!decision || !token.trim()) return;
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    void perform("acceptance", async () => {
      const lot_id = value(form, "lot_id");
      const accepted = value(form, "accepted_kg");
      const accepted_kg = Number(accepted);
      if (!lot_id || !accepted || !Number.isSafeInteger(accepted_kg) || accepted_kg <= 0) throw new Error("Выберите партию и укажите принятую массу в килограммах.");
      const fact = await carrierRequest<Acceptance>("/execution-events", token.trim(), { decision_id: decision.id, lot_id, accepted_kg, ...sourceDates(form, "occurred_at") });
      setFacts(facts => [...facts.filter(item => item.id !== fact.id), fact]);
      formElement.reset();
      setStatus("Конечная приёмка записана.");
    });
  }

  return <section className="carrier-replan" id="carrier-replan" aria-labelledby={titleId}>
    <header className="carrier-replan-head">
      <div><h1 id={titleId} tabIndex={-1}>Перепланирование</h1><p className="carrier-replan-context">Общий рейс перевозчика на Яне</p></div>
      <form className="carrier-replan-demo" onSubmit={runDemo}>
          <label className="carrier-replan-field">Учебный промер, см<input type="number" min="0" max="1000" step="any" required value={demoDepth} disabled={Boolean(busy)} onChange={event => setDemoDepth(event.target.value)}/></label>
        <button className="small-button" type="button" disabled={Boolean(busy)} onClick={() => setDemoDepth("93")}>Стресс · 93 см</button>
        <button className="button primary" type="submit" disabled={Boolean(busy)}><Icon name="route" size={17}/>{busy === "demo" ? "Расчёт…" : "Пересчитать учебный рейс"}</button>
      </form>
    </header>
    {status && <p className="carrier-replan-status" role="status">{status}</p>}
    {error && <p className="inline-error" role="alert">{error}</p>}
    {result && plan && <Comparison result={result} plan={plan} onStrategy={setStrategy} canChoose={!busy && !decision}/>}

    <details className="panel carrier-replan-card carrier-replan-auth">
      <summary>Ввести промер и записать решение</summary>
      <form className="carrier-replan-block" onSubmit={recordObservation}>
        <fieldset className="carrier-replan-form" disabled={Boolean(busy)}>
          <label className="carrier-replan-field">Ключ локального пилота<input type="password" autoComplete="off" required value={token} onChange={event => setToken(event.target.value)}/></label>
          <label className="carrier-replan-field">Глубина, см<input name="depth_cm" type="number" min="0" max="1000" step="any" required/></label>
          <SourceFields observation/>
          <div className="carrier-replan-actions carrier-replan-wide"><button className="button primary" type="submit">{busy === "calculate" ? "Запись и расчёт…" : "Записать промер и рассчитать"}</button></div>
        </fieldset>
      </form>
      {result?.runId && plan && <div className="carrier-replan-block">
        {decision ? <p className="carrier-replan-status">Записано решение «{planLabel(decision.strategy)}» · {decision.reason}</p> : <form onSubmit={recordDecision}>
          <fieldset className="carrier-replan-form" disabled={Boolean(busy) || !token.trim()}>
            <label className="carrier-replan-field carrier-replan-wide">Причина решения<textarea name="reason" maxLength={1000} rows={2} required/></label>
            <div className="carrier-replan-actions carrier-replan-wide"><button className="button primary" type="submit">{busy === "decision" ? "Сохранение…" : "Записать решение"}</button><span className="carrier-replan-status">{planLabel(plan.strategy)}</span></div>
          </fieldset>
        </form>}
      </div>}
      {decision && decidedPlan && <div className="carrier-replan-block">
        <h3>Конечная приёмка</h3>
        {lotsForAcceptance.length > 0 ? <form onSubmit={recordAcceptance}>
          <fieldset className="carrier-replan-form" disabled={Boolean(busy) || !token.trim()}>
            <label className="carrier-replan-field">Партия<select name="lot_id" defaultValue="" required><option value="" disabled>Выберите партию</option>{lotsForAcceptance.map(row => <option value={row.lot} key={row.lot}>{row.cargo_label}</option>)}</select></label>
            <label className="carrier-replan-field">Принято, кг<input name="accepted_kg" type="number" min="1" step="1" required/></label>
            <SourceFields/>
            <div className="carrier-replan-actions carrier-replan-wide"><button className="button primary" type="submit">{busy === "acceptance" ? "Запись…" : "Записать приёмку"}</button></div>
          </fieldset>
        </form> : <p className="carrier-replan-status">По этому решению нет остатка для записи приёмки.</p>}
        {facts.length > 0 && <ul className="carrier-replan-facts" aria-label="Фактически принятое">{facts.map(fact => <li key={fact.id}>{decidedPlan.rows.find(row => row.lot === fact.lot_id)?.cargo_label ?? fact.lot_id} · <strong>{tonnes(fact.accepted_kg)}</strong> · приёмка {displayTime(fact.occurred_at)} · известно {displayTime(fact.known_at)} · <SourceLink source={fact.source_ref} label="Источник акта"/></li>)}</ul>}
      </div>}
    </details>
  </section>;
}
