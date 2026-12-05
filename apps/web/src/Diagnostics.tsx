import { useEffect, useState } from "react";
import type { Risk } from "./contracts";
import { SourceLink } from "./Forecast";
import { Icon } from "./icons";
import { date, number, shortDate, stamp, tonnes } from "./presentation";
import "./diagnostics.css";

interface DiagnosticReading {
  at: string;
  due_kg: number | null;
  accepted_kg: number | null;
  gap_kg: number | null;
  shortfall_kg: number | null;
  deadline: string | null;
  hours_to_deadline: number | null;
  latest_start: string | null;
  hours_to_latest_start: number | null;
  timing_basis?: Risk["timing_basis"];
  mobilization_kg: number | null;
  source_ref: string | null;
  source_known_at: string | null;
  basis: string | null;
}

interface DiagnosticsData {
  current: DiagnosticReading;
  first_signal: DiagnosticReading | null;
  manifest_known_at?: string | null;
  days: DiagnosticReading[];
  basin_summaries: {
    scope: string;
    as_at: string;
    known_at: string;
    source_ref: string;
    quality: string;
    plan_minus_delivered_t: number;
    shipped_minus_delivered_t: number;
  }[];
}

const mass = (kg: number | null) => kg === null ? "Нет данных" : tonnes(kg);
const duration = (hours: number | null) => hours === null ? "Нет данных" : `${number.format(Math.abs(hours))} ч${hours < 0 ? " назад" : ""}`;

function Timing({ reading }: { reading: DiagnosticReading }) {
  const expired = reading.timing_basis === "expired_schedule" || (reading.hours_to_latest_start ?? 0) < 0;
  return <dl className="diagnostics-pair">
    <div>
      <dt>{(reading.hours_to_deadline ?? 0) < 0 ? "Срок приёмки прошёл" : "До срока приёмки"}</dt>
      <dd>{duration(reading.hours_to_deadline)}{reading.deadline && <small><time dateTime={reading.deadline}>{stamp(reading.deadline)}</time></small>}</dd>
    </div>
    <div>
      <dt>{expired ? "Истёкший рубеж по расписанию" : "До крайнего начала мобилизации"}{reading.mobilization_kg !== null && ` · ${tonnes(reading.mobilization_kg)}`}</dt>
      <dd>{duration(reading.hours_to_latest_start)}{reading.latest_start && <small><time dateTime={reading.latest_start}>{stamp(reading.latest_start)}</time></small>}{expired && <small>По условиям этого среза</small>}</dd>
    </div>
  </dl>;
}

function DiagnosticContent({ data, onCutoff }: { data: DiagnosticsData; onCutoff: (at: string) => void }) {
  const { current, days, first_signal: signal, manifest_known_at: manifest, basin_summaries: basins } = data;
  const readings = new Map(days.map(row => [row.at.slice(0, 10), row]));
  const dates = Array.from({ length: 8 }, (_, index) => `2026-09-${17 + index}`);
  return <div className="diagnostics-stack">
    <div className="diagnostics-overview">
      <section className="diagnostics-block" aria-labelledby="diagnostics-first-title">
        <h3 id="diagnostics-first-title">Первый сигнал риска</h3>
        {signal ? <>
          <p className="diagnostics-subtitle"><time dateTime={signal.at}>{stamp(signal.at)}</time> · недопоставка {mass(signal.shortfall_kg)}</p>
          <Timing reading={signal}/>
          {signal.basis && <p className="diagnostics-subtitle">{signal.basis}</p>}
          {signal.source_ref ? <p className="diagnostics-subtitle">{signal.source_known_at && <>Доступно с {stamp(signal.source_known_at)} · </>}<SourceLink source={signal.source_ref} label="Источник прогноза"/></p>
            : <p className="diagnostics-subtitle">Учебный сценарий</p>}
        </> : <p className="diagnostics-subtitle">{current.shortfall_kg === null ? "Данных для определения первого сигнала нет." : "В проверенном периоде риск пока не выявлен."}</p>}
      </section>
      <section className="diagnostics-block" aria-labelledby="diagnostics-current-title">
        <h3 id="diagnostics-current-title">На выбранный срез</h3>
        <p className="diagnostics-subtitle"><time dateTime={current.at}>{stamp(current.at)}</time></p>
        <dl className="diagnostics-pair">
          <div><dt>Отставание к дате</dt><dd>{mass(current.gap_kg)}</dd></div>
          <div><dt>Недопоставка к сроку</dt><dd>{mass(current.shortfall_kg)}</dd></div>
        </dl>
        {current.due_kg === 0 && current.gap_kg === 0 && (current.shortfall_kg ?? 0) > 0
          ? <p className="diagnostics-subtitle">К дате среза план ещё не требует приёмки. Без корректировки к сроку под риском {tonnes(current.shortfall_kg)}.</p>
          : <p className="diagnostics-subtitle">Отставание считается по календарному плану и актам на дату среза. Недопоставка — прогноз по исходному плану к сроку.</p>}
        {current.deadline && <Timing reading={current}/>}
      </section>
    </div>

    <section aria-labelledby="diagnostics-days-title">
      <h3 id="diagnostics-days-title">Лента 17–24 сентября</h3>
      <p className="diagnostics-subtitle">Начало суток, UTC</p>
      <ol className="diagnostics-days">
        {dates.map(day => {
          const row = readings.get(day);
          const at = `${day}T00:00:00Z`;
          const isCurrent = current.at.slice(0, 10) === day;
          return <li key={day}>
          <button type="button" className="small-button diagnostics-day-button" aria-current={isCurrent ? "date" : undefined} onClick={() => onCutoff(at)}>
            <time dateTime={at}>{shortDate(at)}</time>
          </button>
          {signal?.at.slice(0, 10) === day && <p className="diagnostics-risk-value">Первый сигнал риска</p>}
          {manifest?.slice(0, 10) === day && <p>Доступен учебный манифест · <time dateTime={manifest}>{stamp(manifest)}</time></p>}
          {!row || row.shortfall_kg === null && row.gap_kg === null ? <p className="muted">{Date.parse(at) > Date.parse(current.at) ? "После среза" : "Нет данных"}</p> : <dl>
            <div><dt>Отставание</dt><dd>{mass(row.gap_kg)}</dd></div>
            <div><dt>Под риском</dt><dd className={(row.shortfall_kg ?? 0) > 0 ? "diagnostics-risk-value" : undefined}>{mass(row.shortfall_kg)}</dd></div>
          </dl>}
        </li>; })}
      </ol>
    </section>

    {basins.length > 0 && <section aria-labelledby="diagnostics-basin-title">
      <h3 id="diagnostics-basin-title">Опубликованная сводка бассейна</h3>
      <div className="diagnostics-stack">
        {basins.map(report => <article className="diagnostics-block" key={`${report.source_ref}-${report.scope}-${report.as_at}`}>
          <h4>{report.scope}</h4>
          <p className="diagnostics-subtitle">Состояние на <time dateTime={report.as_at}>{date(report.as_at)}</time> · доступно с <time dateTime={report.known_at}>{stamp(report.known_at)}</time></p>
          <dl className="diagnostics-pair">
            <div><dt>До сезонного плана</dt><dd>{number.format(report.plan_minus_delivered_t)} т</dd></div>
            <div><dt>Разница между отгруженным и доставленным</dt><dd>{number.format(report.shipped_minus_delivered_t)} т</dd></div>
          </dl>
          <p className="diagnostics-subtitle">{report.quality}</p>
          <SourceLink source={report.source_ref} label="Источник сводки"/>
        </article>)}
      </div>
    </section>}
  </div>;
}

export function Diagnostics({ scenarioId, query, revision, originalCargo, onCutoff, onReplan }: {
  scenarioId: string;
  query: string;
  revision?: string;
  originalCargo?: string;
  onCutoff: (at: string) => void;
  onReplan: () => void;
}) {
  const params = new URLSearchParams(query);
  if (revision) params.set("revision", revision);
  const endpoint = `/api/v1/scenarios/${encodeURIComponent(scenarioId)}/diagnostics?${params}`;
  const [response, setResponse] = useState<{ endpoint: string; data?: DiagnosticsData }>();
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setResponse(undefined);
    fetch(endpoint, { signal: controller.signal }).then(response => {
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return response.json() as Promise<DiagnosticsData>;
    }).then(data => {
      if (!controller.signal.aborted) setResponse({ endpoint, data });
    }).catch(() => {
      if (!controller.signal.aborted) setResponse({ endpoint });
    });
    return () => controller.abort();
  }, [endpoint, retry]);

  return <section className="panel diagnostics-panel" id="diagnostics" aria-labelledby="diagnostics-title">
    <div className="panel-header"><div className="panel-title"><span className="heading-icon blue"><Icon name="chart"/></span><h2 id="diagnostics-title" tabIndex={-1}>Диагностика по датам</h2></div></div>
    <div className="panel-body">
      {response?.endpoint !== endpoint ? <p role="status" className="muted">Загрузка диагностики…</p> : response.data ? <>
        {originalCargo && <p className="diagnostics-subtitle">Лента и прогноз исходной поставки · {originalCargo}</p>}
        <DiagnosticContent data={response.data} onCutoff={onCutoff}/>
        <button type="button" className="button primary diagnostics-replan" onClick={onReplan}>Перейти к перепланированию<Icon name="right" size={16}/></button>
      </> :
        <p role="alert" className="inline-error">Диагностика недоступна. <button className="small-button" type="button" onClick={() => setRetry(value => value + 1)}>Повторить</button></p>}
    </div>
  </section>;
}
