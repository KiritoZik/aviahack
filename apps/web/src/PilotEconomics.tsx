import { useEffect, useState } from "react";
import { Icon } from "./icons";
import { number, rub, tonnes } from "./presentation";

type Stage = "pilot" | "scale";
interface Estimate {
  label: string;
  timely_kg: number;
  emergency_air_kg: number;
  replaced_kg: number;
  logistics_cost_rub: number;
  logistics_savings_rub: number;
  net_effect_rub: number;
  break_even_cohort_t: number;
  air_rub_t: number;
  alternative_rub_t: number;
  early_extra_rub_t: number;
  replacement_percent_of_air: number;
  timely_gain_pp: number;
}
interface Economics {
  stage: Stage;
  cohort_t: number;
  timely_before_kg: number;
  emergency_before_kg: number;
  logistics_before_rub: number;
  budget_rub: Record<string, number>;
  reference_cohort_t?: number;
  budget_items?: {
    category: string;
    description: string;
    quantity: number;
    unit: string;
    rate_rub: number;
  }[];
  it_cost_rub: number;
  cases: Estimate[];
}

function Comparison({ data }: { data: Economics }) {
  const ordinary = "Обычный процесс";
  const values = (label: string, before: string, format: (row: Estimate) => string) =>
    <tr key={label}><th scope="row">{label}</th><td>{before}</td>
      {data.cases.map(row => <td key={row.label}>{format(row)}</td>)}</tr>;
  return <>
    <p className="muted">Сценарий для {number.format(data.cohort_t)} т. Исходные допущения — 85% массы в срок, 5% экстренной авиацией и 35 000 ₽/т на перевозку. Фактический эффект предстоит измерить по актам и счетам.</p>
    <div className="pilot-table-scroll"><table className="pilot-table">
      <thead><tr><th scope="col">За сезон</th><th scope="col">{ordinary}</th>{data.cases.map(c => <th key={c.label} scope="col">{c.label}</th>)}</tr></thead>
      <tbody>
        {values("Принято в срок", tonnes(data.timely_before_kg), c => tonnes(c.timely_kg))}
        {values("Экстренная авиация", tonnes(data.emergency_before_kg), c => tonnes(c.emergency_air_kg))}
        {values("Затраты на перевозку", rub(data.logistics_before_rub), c => rub(c.logistics_cost_rub))}
        {values("Экономия на перевозке", "—", c => rub(c.logistics_savings_rub))}
        {values("Эффект за вычетом ИТ", "—", c => rub(c.net_effect_rub))}
        {values("Окупаемость при объёме от", "—", c => number.format(c.break_even_cohort_t) + " т")}
      </tbody>
    </table></div>
    <details className="detail"><summary>Формула, ставки и бюджет</summary>
      <p>Замещённая авиамасса × разница ставок − доплата за раннюю доставку других партий − расходы на ИТ. При отрицательном итоге расходы превышают расчётную экономию.</p>
      {data.cases.map(c => <p key={c.label}><strong>{c.label}.</strong> Замещение {c.replacement_percent_of_air}% авиамассы ({tonnes(c.replaced_kg)}). Ставки {rub(c.air_rub_t)}/т и {rub(c.alternative_rub_t)}/т. Ещё {c.timely_gain_pp}% массы прибывает вовремя при доплате {rub(c.early_extra_rub_t)}/т.</p>)}
      {data.budget_items?.length ? <>
        <p>Смета для {number.format(data.reference_cohort_t ?? data.cohort_t)} т.</p>
        <div className="pilot-table-scroll"><table className="pilot-table">
          <thead><tr><th scope="col">Статья сметы</th><th scope="col">Объём</th><th scope="col">Ставка</th><th scope="col">Сумма</th></tr></thead>
          <tbody>{data.budget_items.map(item => <tr key={item.description}>
            <th scope="row">{item.category}. {item.description}</th>
            <td>{number.format(item.quantity)} {item.unit}</td><td>{rub(item.rate_rub)}</td>
            <td>{rub(item.quantity * item.rate_rub)}</td>
          </tr>)}</tbody>
        </table></div>
      </> : <dl className="short-data">{Object.entries(data.budget_rub).map(([label, amount]) =>
        <div key={label}><dt>{label}</dt><dd>{rub(amount)}</dd></div>)}</dl>}
      <p><strong>Всего ИТ</strong> {rub(data.it_cost_rub)}</p>
    </details>
    <details className="detail"><summary>Какие данные нужны для оценки факта</summary>
      <p>Недопоставка измеряется по дедлайнам и конечным актам, экстренная доставка — по накладным и счетам. Для простоев нужны журналы судов и причалов, для порчи — акты списания, для дней дефицита — остатки в пункте и суточное потребление.</p>
    </details>
  </>;
}

export function PilotEconomics() {
  const [stage, setStage] = useState<Stage>("pilot");
  const [mass, setMass] = useState(200);
  const [draft, setDraft] = useState("200");
  const [attempt, retry] = useState(0);
  const [data, setData] = useState<Economics>();
  const [failedKey, setFailedKey] = useState("");
  const key = new URLSearchParams({ stage, cohort_t: String(mass) }).toString();
  useEffect(() => {
    const controller = new AbortController();
    setFailedKey("");
    fetch("/api/v1/pilot/economics?" + key, {signal: controller.signal}).then(response => {
      if (!response.ok) throw new Error(String(response.status));
      return response.json() as Promise<Economics>;
    }).then(result => { if (!controller.signal.aborted) setData(result); })
      .catch(() => { if (!controller.signal.aborted) setFailedKey(key); });
    return () => controller.abort();
  }, [key, attempt]);
  function choose(stage: Stage) {
    const amount = stage === "pilot" ? 200 : 2000;
    setStage(stage); setMass(amount); setDraft(String(amount));
  }
  return <section className="panel" id="economics" aria-labelledby="economics-heading">
    <div className="panel-header"><div className="panel-title"><span className="heading-icon blue"><Icon name="coin"/></span><h1 id="economics-heading" tabIndex={-1}>Экономика пилота</h1></div></div>
    <div className="panel-body pilot-economics">
      <form className="pilot-inputs" onSubmit={event => {event.preventDefault(); setMass(Number(draft));}}>
        <label className="field">Этап<select value={stage} onChange={event => choose(event.target.value as Stage)}>
          <option value="pilot">Пилот · внедрение</option><option value="scale">Масштабирование · сезон</option>
        </select></label>
        <label className="field">Объём поставок, т<input type="number" min="1" max="1000000" step="1" required value={draft} onChange={event => setDraft(event.target.value)}/></label>
        <button className="small-button" type="submit">Пересчитать</button>
      </form>
      {failedKey === key ? <p role="alert">Расчёт недоступен. <button className="small-button" type="button" onClick={() => retry(v => v + 1)}>Повторить</button></p>
        : data?.stage === stage && data.cohort_t === mass ? <Comparison data={data}/> : <p role="status">Считаем эффект…</p>}
    </div>
  </section>;
}
