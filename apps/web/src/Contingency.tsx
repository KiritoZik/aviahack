import { SourceLink } from "./Forecast";
import { modeLabel, number, rub, stamp, tonnes } from "./presentation";

type Candidate = {
  path_id: string;
  label: string;
  modes: Array<keyof typeof modeLabel>;
  resources: string[];
  status: "feasible" | "conditional" | "excluded" | "standby";
  capacity_kg: number;
  acceptance_at: string;
  latest_start: string;
  known_at: string;
  source_ref: string;
  assumptions: string | null;
  reasons: string[];
  fixed_cost_rub: number;
  rate_rub_kg: number;
  exposure_points: number;
};

type Load = {
  moves: { path_id: string; kg: number; volume_m3: number; cost_rub: number }[];
  deadline_kg: number;
  shortfall_kg: number;
  remaining_kg: number;
  transport_cost_rub: number;
  shortfall_cost_rub: number;
  total_cost_rub: number;
  exposure_kg_points: number;
  latest_start: string | null;
  acceptance_at: string | null;
};

type Plan = Load & {
  strategy: "deliverability" | "cost" | "time";
  latest_start: string;
  acceptance_at: string;
};

export type ContingencyAnalysis = {
  origin_class: "synthetic";
  known_at: string;
  source_ref: string;
  exposure_basis: string;
  deadline: string;
  baseline_kg: number | null;
  baseline_cost_rub: number | null;
  shortfall_rub_kg: number;
  shortfall_without_reserve_rub: number | null;
  status: "proposal" | "conditional" | "no_solution" | "fulfilled";
  plans: Plan[];
  candidates: Candidate[];
  economic: Load | null;
  economic_scenarios?: { shortfall_rub_kg: number; load: Load }[];
};

const strategyLabel: Record<Plan["strategy"], string> = {
  deliverability: "Меньше экспозиция",
  cost: "Меньше затраты",
  time: "Раньше приёмка",
};

const statusLabel: Record<Candidate["status"], string> = {
  feasible: "Допустим по сценарию",
  conditional: "Нужно подтверждение",
  excluded: "Исключён",
  standby: "Резерв не требуется",
};

function CandidateDetail({ candidate }: { candidate: Candidate }) {
  const tone = candidate.status === "feasible" ? "green" : candidate.status === "conditional" ? "amber" : "neutral";
  return <details className="detail path-detail">
    <summary><span>{candidate.label}</span><span className={`badge ${tone}`}>{statusLabel[candidate.status]}</span></summary>
    <div className="path-content">
      <p className="muted">{candidate.modes.map(mode => modeLabel[mode]).join(" · ")} · {candidate.resources.join(", ")}</p>
      {candidate.assumptions && <p>{candidate.assumptions}</p>}
      {candidate.reasons.length > 0 && <ul className="compact-list">{candidate.reasons.map(reason => <li key={reason}>{reason}</li>)}</ul>}
      <dl className="path-capacity">
        {candidate.capacity_kg > 0 && <div><dt>Вместимость в расчёте</dt><dd>{tonnes(candidate.capacity_kg)}</dd></div>}
        <div><dt>Решение до</dt><dd><time dateTime={candidate.latest_start}>{stamp(candidate.latest_start)}</time></dd></div>
        <div><dt>Расчётная приёмка</dt><dd><time dateTime={candidate.acceptance_at}>{stamp(candidate.acceptance_at)}</time></dd></div>
        <div><dt>Постоянные расходы</dt><dd>{rub(candidate.fixed_cost_rub)}</dd></div>
        <div><dt>Ставка</dt><dd>{rub(candidate.rate_rub_kg)}/кг</dd></div>
        <div><dt>Балл рейса</dt><dd>{candidate.exposure_points}</dd></div>
      </dl>
      <p className="muted">Параметры известны с <time dateTime={candidate.known_at}>{stamp(candidate.known_at)}</time> · <SourceLink source={candidate.source_ref} label="Источник параметров"/></p>
    </div>
  </details>;
}

export function Contingency({ value }: { value?: ContingencyAnalysis | null }) {
  if (!value) return null;
  const labels = new Map(value.candidates.map(candidate => [candidate.path_id, candidate.label]));
  const withoutReserve = value.baseline_cost_rub === null || value.shortfall_without_reserve_rub === null
    ? null : value.baseline_cost_rub + value.shortfall_without_reserve_rub;
  return <section className="allocation-comparison" aria-labelledby="contingency-title">
    <div className="analysis-section-heading">
      <div><h3 id="contingency-title">Резервный план доставки</h3><p>Срок поставки <time dateTime={value.deadline}>{stamp(value.deadline)}</time></p></div>
      <span className="badge neutral">Учебный расчёт</span>
    </div>
    {value.plans.length > 0 ? <>
      <div className="allocation-summary">
        <div><h4>Без резервных рейсов</h4><p><strong>{tonnes(value.baseline_kg)}</strong> к сроку</p>{withoutReserve !== null && <p>Расходы и штраф {rub(withoutReserve)}</p>}</div>
        <div><h4>С резервными рейсами</h4><p><strong>{tonnes(value.plans[0].deadline_kg)}</strong> к сроку</p><p>Остаток к перевозке {tonnes(value.plans[0].remaining_kg)}</p></div>
      </div>
      <ol className="allocation-rows" aria-label="Стратегии резервного плана">
        {value.plans.map(plan => <li key={plan.strategy}>
          <div>
            <strong>{strategyLabel[plan.strategy]}</strong>
            <ul className="compact-list">{plan.moves.map(move => <li key={move.path_id}>{labels.get(move.path_id) ?? move.path_id} · {tonnes(move.kg)} · {number.format(move.volume_m3)} м³</li>)}</ul>
          </div>
          <dl>
            <div><dt>Перевозка</dt><dd>{rub(plan.transport_cost_rub)}</dd></div>
            <div><dt>Штраф за недовоз {tonnes(plan.shortfall_kg)}</dt><dd>{rub(plan.shortfall_cost_rub)}</dd></div>
            <div><dt>Расходы и штраф</dt><dd>{rub(plan.total_cost_rub)}</dd></div>
            <div><dt>Экспозиция</dt><dd>{number.format(plan.exposure_kg_points / 1000)} т × балл</dd></div>
            <div><dt>Решение до</dt><dd><time dateTime={plan.latest_start}>{stamp(plan.latest_start)}</time></dd></div>
            <div><dt>Приёмка</dt><dd><time dateTime={plan.acceptance_at}>{stamp(plan.acceptance_at)}</time></dd></div>
          </dl>
        </li>)}
      </ol>
    </> : <p className="analytics-empty">{value.status === "fulfilled" ? "Резервный план не требуется." : value.status === "conditional" ? "Для расчёта нужны подтверждённые условия рейса." : "Доступные резервные рейсы не успевают к сроку."}</p>}
    {value.economic && <details className="detail comparison-method">
      <summary>Экономически оправданный объём · {tonnes(value.economic.deadline_kg)} к сроку</summary>
      <p>При тарифе недовоза {rub(value.shortfall_rub_kg)}/кг минимум расходов и штрафа составляет <strong>{rub(value.economic.total_cost_rub)}</strong>.</p>
      {value.economic.moves.length > 0 ? <ul className="compact-list">{value.economic.moves.map(move => <li key={move.path_id}>{labels.get(move.path_id) ?? move.path_id} · {tonnes(move.kg)}</li>)}</ul> : <p>Минимум достигается без дополнительных рейсов.</p>}
      <dl className="path-capacity">
        <div><dt>Перевозка</dt><dd>{rub(value.economic.transport_cost_rub)}</dd></div>
        <div><dt>Штраф</dt><dd>{rub(value.economic.shortfall_cost_rub)}</dd></div>
        <div><dt>Недопоставка к сроку</dt><dd>{tonnes(value.economic.shortfall_kg)}</dd></div>
      </dl>
      {value.economic_scenarios && value.economic_scenarios.length > 0 && <div className="pilot-table-scroll">
        <table className="pilot-table">
          <caption>Как меняется решение при другой цене недовоза</caption>
          <thead><tr><th scope="col">Штраф за кг</th><th scope="col">К сроку</th><th scope="col">Недопоставка</th><th scope="col">Расходы и штраф</th></tr></thead>
          <tbody>{value.economic_scenarios.map(({ shortfall_rub_kg, load }) => <tr key={shortfall_rub_kg}>
            <th scope="row">{rub(shortfall_rub_kg)}</th><td>{tonnes(load.deadline_kg)}</td><td>{tonnes(load.shortfall_kg)}</td><td>{rub(load.total_cost_rub)}</td>
          </tr>)}</tbody>
        </table>
      </div>}
    </details>}
    <details className="detail comparison-method">
      <summary>Как сравниваем резервные планы</summary>
      <p>Стратегии сравниваются при одинаковой максимальной массе к сроку. Рейсы с общими ресурсами учитывают интервалы работы, подход и утверждённые брони.</p>
      <p>Учебный штраф за недовоз · {rub(value.shortfall_rub_kg)}/кг. {value.exposure_basis}</p>
      <p><SourceLink source={value.source_ref} label="Источник параметров сценария"/></p>
    </details>
    {value.candidates.length > 0 && <details className="detail">
      <summary>Рейсы, источники и ограничения</summary>
      {value.candidates.map(candidate => <CandidateDetail key={candidate.path_id} candidate={candidate}/>)}
    </details>}
  </section>;
}
