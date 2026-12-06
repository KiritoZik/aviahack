import { lazy, Suspense, useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { CalendarDays, ChevronDown, Waves, X } from "lucide-react";
import { readMapView, season } from "./voyages";
import { createRoot } from "react-dom/client";
import { demoId, fetchEvaluation, fetchSnapshot, listScenarios } from "./api";
import type { Evaluation, PublishedFact, Scenario, Snapshot, Totals } from "./contracts";
import { Recommendations } from "./Recommendations";
import { StationForecast } from "./StationForecast";
import { SeasonalCatalog, SeasonalEvidence, seasonalEpisode, readSeasonalView, setSeasonalQuery, type SeasonalView } from "./SeasonalEvidence";
import { DispatcherSounding, EvidenceDetails, RiskEvidence, SourceLink } from "./Forecast";
import { CarrierReplan } from "./CarrierReplan";
import { decisionUrl, readCarrierLink, type CarrierLink } from "./carrier-api";
import { LotExecution, selectedLotState } from "./LotExecution";
import { Diagnostics } from "./Diagnostics";
import { DecisionLog } from "./DecisionLog";
import { HydroMeteo } from "./HydroMeteo";
import { HydroValidation } from "./HydroValidation";
import { PilotEconomics } from "./PilotEconomics";
import { HydroReview } from "./HydroReview";
import { JointHistory } from "./JointHistory";
import { Icon, type IconName } from "./icons";
import { date, nodeLabel, number, riskStatus, rub, stamp, strategyLabel, time, tonnes, yanaId, scenarioContext } from "./presentation";
import { RouteMap } from "./RouteMap";
import "./styles.css";
import "./analytics.css";
import "./dispatch-tools.css";
import "./dispatch-depth.css";
import "./dashboard.css";

const DispatchBoard = lazy(() => import("./DispatchBoard"));

const initialUrl = new URLSearchParams(location.search);
const initialScenario = initialUrl.get("scenario") === "yana-food-v1" ? yanaId : initialUrl.get("scenario");
const cutoffDate = new Intl.DateTimeFormat("ru-RU", { day: "2-digit", month: "2-digit", year: "2-digit", timeZone: "UTC" });
const customCutoff = "custom";
const navigation = [
  { id: "dispatch", label: "Обзор поставки", short: "Навигация", icon: "waves" },
  { id: "carrier", label: "Перепланирование", short: "Пересчёт", icon: "route" },
  { id: "plan", label: "План завоза", short: "План", icon: "overview" },
  { id: "diagnostics", label: "Диагностика по датам", short: "Сигнал", icon: "clock" },
  { id: "route-map", label: "Карта маршрута", short: "Карта", icon: "map" },
  { id: "risk", label: "Риск поставки", short: "Риск", icon: "alert" },
  { id: "forecast", label: "Прогноз по реке", short: "Прогноз", icon: "chart" },
  { id: "recommendations", label: "Варианты маршрута", short: "Варианты", icon: "route" },
  { id: "history", label: "Исторический исход", short: "Исход", icon: "history" },
  { id: "economics", label: "Экономика пилота", short: "Эффект", icon: "coin" },
  { id: "seasonal", label: "Сезонные сценарии", short: "Сценарии", icon: "calendar" },
] as const;
type Section = typeof navigation[number]["id"];

const primaryNav = [
  { id: "dispatch", label: "Обзор" },
  { id: "carrier", label: "Перепланирование" },
  { id: "diagnostics", label: "Диагностика" },
] as const;

const sectionGroups = [
  { title: "Поставка", ids: ["seasonal", "plan", "route-map", "risk", "recommendations"] },
  { title: "Аналитика", ids: ["forecast", "history", "economics"] },
];

function Brand() {
  return <span className="shell-brand"><span className="shell-mark"><Icon name="waves" size={23}/></span><strong>Северный Альянс</strong></span>;
}

function Field({ label, icon, value, onChange, children }: { label: string; icon: IconName; value: string; onChange: (value: string) => void; children: ReactNode }) {
  return <label className="field"><span>{label}</span><span className="select-wrap"><Icon name={icon} size={17}/><select aria-label={label} value={value} onChange={event => onChange(event.target.value)}>{children}</select><Icon name="down" size={14}/></span></label>;
}

function parseCutoff(value: string) {
  const parsed = /^(\d{4}-\d{2}-\d{2})[Tt ](\d{2}:\d{2})(?::(\d{2})(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})$/i.exec(value);
  if (!parsed) return undefined;
  const [, day, time, seconds = "00", fraction = "", zone] = parsed;
  if (day.startsWith("0000")) return undefined;
  const wallTime = `${day}T${time}:${seconds}`;
  const date = new Date(`${wallTime}Z`);
  const normalized = `${wallTime}${fraction}${zone.toUpperCase().replace(/^([+-]\d{2})(\d{2})$/, "$1:$2")}`;
  const year = new Date(normalized).getUTCFullYear();
  if (year < 1 || year > 9999 || !Number.isFinite(year) || !date.toISOString().startsWith(wallTime)) return undefined;
  return normalized;
}

const cutoffInput = (value: string) => value ? new Date(value).toISOString().slice(0, -1) : "";

function Metrics({ totals }: { totals: Totals }) {
  const { season_kg: season, due_kg: due, accepted_kg: accepted, gap_kg: gap, remaining_kg: remaining } = totals;
  const scale = season !== null && season > 0 ? Math.max(season, due ?? 0, accepted ?? 0) : null;
  const percent = (kg: number) => scale === null ? 0 : kg / scale * 100;

  return <section className="shipment-metrics" aria-labelledby="metrics-title">
    <div className="metric-heading"><h2 id="metrics-title">Исполнение плана</h2><span>Учебная поставка</span></div>
    <div className="execution-summary">
      <div className="execution-main">
        <dl className="execution-measures">
          <div className="execution-fact"><dt><i className="execution-key"/>Принято к дате</dt><dd>{tonnes(accepted)}</dd></div>
          <div className="execution-due"><dt><i className="execution-key"/>План к дате</dt><dd>{tonnes(due)}</dd></div>
        </dl>
        {scale !== null && (due !== null || accepted !== null) && <div className="execution-chart" aria-hidden="true">
          <div className="execution-track">
            {due !== null && <span className="execution-planned" style={{ width: `${percent(due)}%` }}/>}
            {accepted !== null && <span className="execution-accepted" style={{ width: `${percent(accepted)}%` }}/>}
            {due !== null && <span className="execution-marker" style={{ left: `${percent(due)}%` }}/>}
            {season !== null && season < scale && <span className="execution-season-marker" style={{ left: `${percent(season)}%` }}/>}
          </div>
          <div className="execution-axis"><span>0</span>{season !== null && season < scale && <span>План сезона · {tonnes(season)}</span>}<span>{tonnes(scale)}</span></div>
        </div>}
      </div>
      <dl className="execution-context">
        <div><dt>План сезона</dt><dd><strong>{tonnes(season)}</strong>{remaining !== null && <small>Осталось {tonnes(remaining)}</small>}</dd></div>
        <div className={gap !== null && gap > 0 ? "execution-gap" : undefined}><dt>Отставание к дате</dt><dd><strong>{tonnes(gap)}</strong></dd></div>
      </dl>
    </div>
    {totals.completeness === "unknown" && totals.missing_reason && <p className="metrics-notice">{totals.missing_reason}</p>}
  </section>;
}

function PublishedFacts({ facts, title = "Опубликованные сведения" }: { facts: PublishedFact[]; title?: string }) {
  const titleId = useId();
  const groups = new Map<string, PublishedFact[]>();
  for (const fact of facts) {
    const group = groups.get(fact.scope) ?? [];
    group.push(fact);
    groups.set(fact.scope, group);
  }
  return <section className="panel published-panel" aria-labelledby={titleId}>
    <div className="panel-header">
      <div className="panel-title"><span className="heading-icon blue"><Icon name="document"/></span><h2 id={titleId}>{title}</h2></div>
    </div>
    <div className="panel-body">
      {facts.length === 0 ? <p className="muted">К срезу сведений нет.</p> : [...groups].map(([scope, rows]) => {
        const qualifiers = [...new Set(rows.map(fact => fact.quality).filter(Boolean))];
        return <div className="published-scope" key={scope}>
          <h3>{scope}</h3>
          <ul>{rows.map((fact, index) => <li key={`${fact.measure}-${fact.as_at}-${index}`}>
            <span>{fact.measure}</span>
            <strong>{number.format(fact.value_t)} т</strong>
            <span className="published-dates">На <time dateTime={fact.as_at}>{date(fact.as_at)}</time><br/>Доступно с <time dateTime={fact.known_at}>{stamp(fact.known_at)}</time></span>
            {/^https?:\/\//i.test(fact.source_ref) ? <a href={fact.source_ref} className="source-link" target="_blank" rel="noreferrer" aria-label={`Источник: ${fact.measure}, ${scope}`}>Источник <Icon name="external" size={14}/></a> : <span className="published-source">{fact.source_ref}</span>}
          </li>)}</ul>
          {qualifiers.length > 0 && <details className="detail"><summary>Охват и качество сведений</summary>{qualifiers.map(quality => <p className="published-qualifier" key={quality}>{quality}</p>)}</details>}
        </div>;
      })}
    </div>
  </section>;
}

function RiskTiming({ asOf, risk }: { asOf: string; risk: NonNullable<Snapshot["risk"]> }) {
  const slack = risk.status === "fulfilled" ? null : risk.slack_h;
  const expired = risk.timing_basis === "expired_schedule" || (slack !== null && slack < 0);
  const stages = [
    { id: "cutoff", label: "Срез", date: asOf },
    { id: "deadline", label: "Срок поставки", date: risk.deadline },
  ];
  if (risk.status !== "fulfilled") {
    stages.push({ id: "mobilization", label: expired ? "Рубеж по расписанию" : "Крайний старт", date: risk.latest_start ?? "" });
  }
  stages.sort((a, b) => (a.date ? Date.parse(a.date) : Infinity) - (b.date ? Date.parse(b.date) : Infinity));

  const timestamps = stages.filter(stage => stage.date).map(stage => Date.parse(stage.date));
  const first = timestamps[0];
  const duration = timestamps[timestamps.length - 1] - first;
  const position = (date: string) => duration > 0 ? (Date.parse(date) - first) / duration * 100 : 50;
  const start = position(asOf);
  const limit = risk.latest_start && risk.status !== "fulfilled" ? position(risk.latest_start) : null;
  return <div className={expired ? "risk-timing risk-timing-late" : "risk-timing"}>
    <div className="risk-time-caption">
      {slack !== null && <p className="risk-window">
        <Icon name="clock" size={14}/>{expired ? "Рубеж по расписанию истёк " : "Запас на мобилизацию обычного рейса "}<strong>{number.format(Math.abs(slack))} ч</strong>{expired && " назад"}
      </p>}
      <span>UTC</span>
    </div>
    <div className="risk-time-track" aria-hidden="true">
      {limit !== null && <span className="risk-time-window" style={{ left: `${Math.min(start, limit)}%`, width: `${Math.abs(start - limit)}%` }}/>}
      {stages.filter(stage => stage.date).map(stage => <i key={stage.id} className={`risk-time-dot risk-time-${stage.id}`} style={{ left: `${position(stage.date)}%` }}/>)}
    </div>
    <ol className="risk-time-labels" aria-label="Сроки по срезу, UTC">
      {stages.map(stage => <li key={stage.id}><span><i className={`risk-time-key risk-time-${stage.id}`}/>{stage.label}</span>{stage.date ? <time dateTime={stage.date}>{stamp(stage.date).replace(" UTC", "")}</time> : <strong>Нет даты</strong>}</li>)}
    </ol>
    {expired && <small>Рубеж оценён по условиям выбранного среза.</small>}
  </div>;
}

function RiskPanel({ snapshot, go }: { snapshot: Snapshot; go: (section: Section) => void }) {
  const { risk } = snapshot;
  const reservePlan = snapshot.contingency?.plans.find(plan => plan.strategy === "deliverability");
  const reserveOnly = Boolean(reservePlan?.moves.length && !risk?.strategies.length);
  const tone = reserveOnly ? "amber" : risk?.status === "no_solution" ? "red" : risk?.status === "conditional" ? "amber" : "neutral";
  return <section className="panel risk-panel" id="risk" aria-labelledby="risk-title">
    <div className="risk-head">
      <h2 id="risk-title" tabIndex={-1}>Риск поставки</h2>
      {risk && <>
        <div className="risk-output">
          <span>Недопоставка по исходному плану</span>
          <div><strong className={risk.shortfall_kg !== null && risk.shortfall_kg > 0 ? "risk-output-alert" : undefined}>{tonnes(risk.shortfall_kg)}</strong><span className={`badge ${tone}`}><i/>{reserveOnly ? "Предложен резерв" : riskStatus[risk.status]}</span></div>
        </div>
        <RiskTiming asOf={snapshot.as_of} risk={risk}/>
        {reserveOnly && reservePlan && <p className="metrics-notice">Резервный план по учебным условиям даёт {tonnes(reservePlan.deadline_kg)} к сроку. Крайний старт — {stamp(reservePlan.latest_start)}.</p>}
      </>}
    </div>
    <div className="panel-body">
      {risk ? <>
        <dl className="risk-facts"><div><dt>Приёмка без корректировки</dt><dd>{tonnes(risk.expected_kg)}</dd></div></dl>
        <details className="detail risk-basis" id="risk-basis"><summary>Основания риска</summary>
          <p><strong>{snapshot.cargos[snapshot.cargo]} · {snapshot.points[snapshot.point]}</strong> · учебная поставка</p>
          <p><strong>{risk.segment}</strong></p><p>{risk.basis}</p>
          {risk.baseline.reasons.length > 0 && <ul className="compact-list">{risk.baseline.reasons.map((item, index) => <li key={index}>{item}</li>)}</ul>}
          {risk.missing.length > 0 && <ul className="compact-list">{risk.missing.map((item, index) => <li key={index}>{item}</li>)}</ul>}
          <RiskEvidence items={snapshot.evidence} sources={risk.source_refs}/>
        </details>
        <div className="risk-actions">
          <button type="button" className={`button risk-button ${risk.strategies.length || reserveOnly ? "primary" : "secondary"}`} onClick={() => go("recommendations")}>
            {risk.strategies.length || reserveOnly ? "Сравнить варианты" : "Посмотреть ограничения"}<Icon name="arrow" size={18}/>
          </button>
          <button type="button" className="text-button" onClick={() => go("forecast")}><Icon name="chart" size={17}/>Прогноз и источники<Icon name="right" size={14}/></button>
        </div>
      </> : <p className="muted">Расчёт риска для выбранной точки и груза отсутствует.</p>}
    </div>
  </section>;
}

function Operations({ snapshot }: { snapshot: Snapshot }) {
  const { receipts } = snapshot;
  return <section className="panel operations-panel" aria-labelledby="operations-title">
    <div className="panel-header"><div className="panel-title"><span className="heading-icon blue"><Icon name="document"/></span><h2 id="operations-title">Акты по поставке</h2></div></div>
    <div className="panel-body">
      {receipts.length > 0 ? <ol className="receipts">{receipts.slice().sort((a, b) => Date.parse(b.occurred_at) - Date.parse(a.occurred_at)).map(receipt => <li key={`${receipt.act_id}-${receipt.lot}-${receipt.kind}`}>
        <span className={`heading-icon ${receipt.kind === "final" ? "green" : "blue"}`}><Icon name={receipt.kind === "final" ? "check" : "route"} size={17}/></span><div><strong>{receipt.kind === "final" ? "Принято получателем" : "Передано на перевалку"}</strong><span>{nodeLabel(receipt.node, snapshot.points)} · {receipt.source_ref ? <SourceLink source={receipt.source_ref} label="Документ"/> : `акт ${receipt.act_id}`}</span><span>{stamp(receipt.occurred_at)} · известно с {stamp(receipt.known_at)}</span></div><strong>{tonnes(receipt.kg)}</strong>
      </li>)}</ol> : <p className="muted">Операции по выбранной точке и грузу отсутствуют.</p>}
    </div>
  </section>;
}

function outcomeUrl(revision: string) {
  const url = new URL(location.href);
  url.searchParams.set("outcome_revision", revision);
  return url.search;
}

function downloadHistory(snapshot: Snapshot) {
  const rows = [
    ["Срез UTC", "Пункт", "Груз", "Партия", "Тип записи", "Масса, кг", "Событие UTC", "Известно UTC", "Документ"],
    ...(snapshot.lot_states ?? []).flatMap(lot => [
      [snapshot.as_of, nodeLabel(lot.point, snapshot.points), snapshot.cargos[lot.cargo] ?? lot.cargo, lot.lot_id, "Обязательство", lot.obligation_kg],
      [snapshot.as_of, nodeLabel(lot.point, snapshot.points), snapshot.cargos[lot.cargo] ?? lot.cargo, lot.lot_id, "Принято", lot.accepted_kg],
      [snapshot.as_of, nodeLabel(lot.point, snapshot.points), snapshot.cargos[lot.cargo] ?? lot.cargo, lot.lot_id, "Осталось", lot.remaining_kg],
    ]),
    ...snapshot.receipts.map(record => [snapshot.as_of, nodeLabel(record.node, snapshot.points), snapshot.cargos[record.cargo] ?? record.cargo, record.lot,
      record.kind === "transfer" ? "Перевалка" : "Конечный акт", record.kg, record.occurred_at, record.known_at, record.source_ref ?? record.act_id]),
  ];
  const csv = rows.map(row => rows[0].map((_, column) => {
    const value = row[column] ?? "";
    const text = String(value).replaceAll('"', '""');
    return '"' + (/^\s*[=+@-]/.test(text) ? "'" : "") + text + '"';
  }).join(";")).join("\r\n");
  const url = URL.createObjectURL(new Blob(["\ufeff", csv], { type: "text/csv;charset=utf-8" }));
  const download = document.createElement("a");
  download.href = url;
  download.download = `arcticflow-${snapshot.scenario_id}-${snapshot.as_of.slice(0, 10)}.csv`;
  download.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function History({ snapshot, query, carrierLink }: { snapshot: Snapshot; query: string; carrierLink?: CarrierLink }) {
  const [result, setResult] = useState<Evaluation>();
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setFailed(false);
    fetchEvaluation(snapshot.scenario_id, query, controller.signal, snapshot.revision).then(result => {
      if (!controller.signal.aborted) setResult(result);
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, [query, retry, snapshot.scenario_id, snapshot.revision]);
  return <><section className="panel history-panel" id="history" aria-labelledby="history-title">
    <div className="panel-header"><div className="panel-title"><span className="heading-icon blue"><Icon name="history"/></span><h2 id="history-title" tabIndex={-1}>Исторический исход</h2></div>
    </div>
    <div className="panel-body">
      {carrierLink && <JointHistory key={`${carrierLink.snapshotId}/${carrierLink.runId ?? ""}/${carrierLink.decisionId ?? ""}`} link={carrierLink} outcomeRevision={result?.outcome_revision ?? undefined}/>}
      {failed ? <p role="alert" className="inline-error">Не удалось загрузить исход. <button type="button" className="small-button" onClick={() => setRetry(value => value + 1)}>Повторить</button></p> : result ? <>
        {result.ice_checks?.map(({ forecast, report, reported_inside_window }) =>
          <section className="evidence-item" key={forecast.source_ref + forecast.station} aria-label={`Лёд · ${forecast.station}`}>
            <h3>{forecast.river} · пост {forecast.station}</h3>
            <p><strong>{forecast.window_label}</strong> · {forecast.phenomenon} по прогнозу МЧС № {forecast.issue_id}.</p>
            <p>Прогноз доступен с <time dateTime={forecast.known_at}>{stamp(forecast.known_at)}</time>. {forecast.availability_basis}</p>
            <SourceLink source={forecast.source_ref} label="Выпуск МЧС"/>
            {report ? <>
              <h4>Обзор Якутского УГМС за {date(report.report_date)}</h4>
              <p>{report.statement}</p>
              <p>Опубликовано по RSS <time dateTime={report.published_at}>{stamp(report.published_at)}</time>.
                {" "}{reported_inside_window ? "О явлении сообщили внутри прогнозного окна." : "О явлении сообщили вне прогнозного окна."}
                {" "}{report.occurred_at ? `Время появления льда: ${stamp(report.occurred_at)}.` : "Точное время появления льда неизвестно."}</p>
              <SourceLink source={report.source_ref} label="Оригинал обзора"/> · <SourceLink source={report.rss_ref} label="RSS Якутского УГМС"/>
            </> : <p>На этот срез сообщения о наблюдении ещё нет.</p>}
            <p className="muted">Охват — только пост {forecast.station}. Для изменения допуска судна нужны данные по участку и времени перехода.</p>
          </section>)}
        <HydroValidation rows={result.hydro_validation ?? []}/>
        {Boolean(result.hydro_checks?.length) && <HydroReview checks={result.hydro_checks ?? []}/>}
        <details className="detail history-basis" open={!carrierLink}>
          <summary>Расчёт рейсов одной партии · {snapshot.cargos[snapshot.cargo] ?? snapshot.cargo}</summary>
          <div className="history-results">
          <div><h3>Без корректировки · модель</h3><strong>{tonnes(result.baseline_kg)}</strong><p>Ожидаемая приёмка к сроку</p></div>
          <div><h3>С корректировкой · модель</h3>{result.alternatives.length > 0 ? <dl className="short-data">{result.alternatives.map(strategy => <div key={strategy.strategy}><dt>{strategyLabel[strategy.strategy]}</dt><dd>{tonnes(strategy.deadline_kg)} · {rub(strategy.total_cost_rub)}</dd></div>)}</dl> : <p>Сопоставимых вариантов нет.</p>}</div>
          </div>
        </details>
        <details className="detail history-basis"><summary>Как сравниваются исходы</summary>
          <p className="muted">{result.comparison_basis}</p>
          {result.outcome_revision && <p className="carrier-replan-identifiers">Ревизия исходов <code>{result.outcome_revision}</code>{" "}
            <a className="small-button" href={outcomeUrl(result.outcome_revision)}>Открыть этот выпуск исходов</a></p>}
        </details>
        {(result.observed?.length ?? 0) > 0 && <>
          <h3 className="subheading">Исторические публикации, известные к срезу</h3>
          {result.observed?.map((item, index) => <EvidenceDetails key={`${item.source_ref}-${index}`} item={item}/>)}
        </>}
        <h3 className="subheading">Публикации после среза</h3>
        {result.later.length > 0 ? result.later.map((item, index) => <EvidenceDetails key={`${item.source_ref}-${index}`} item={item}/>) : <p className="muted">Поздние публикации по сценарию отсутствуют.</p>}
      </> : <p role="status" className="muted">Загрузка исторического исхода…</p>}
    </div>
  </section>
  {Boolean(result?.published_facts?.length) && <PublishedFacts facts={result?.published_facts ?? []} title="Сводки, известные к срезу"/>}
  {Boolean(result?.later_published_facts?.length) && <PublishedFacts facts={result?.later_published_facts ?? []} title="Сводки после среза"/>}
  </>;
}

function Desk({ scenario, catalog, onScenario }: { scenario: Scenario; catalog: Scenario[]; onScenario: (id: string) => void }) {
  const context = scenarioContext[scenario.id];
  const seasonal = seasonalEpisode(scenario.id);
  const [entryUrl] = useState(() => new URLSearchParams(location.search));
  const linkedScenario = entryUrl.get("scenario");
  const matchedUrl = linkedScenario === scenario.id || (linkedScenario === "yana-food-v1" && scenario.id === yanaId);
  const initialCutoff = matchedUrl ? entryUrl.get("as_of") : null;
  const linkedCutoff = initialCutoff === null ? undefined : parseCutoff(initialCutoff);
  const invalidCutoffLink = initialCutoff !== null && !linkedCutoff;
  const [asOf, setDate] = useState(linkedCutoff ?? scenario.reference_cutoffs[0] ?? "");
  const [custom, setCustom] = useState(invalidCutoffLink || !scenario.reference_cutoffs.includes(asOf));
  const [cutoffDraft, setCutoffDraft] = useState(() => cutoffInput(asOf));
  const [cutoffError, setCutoffError] = useState(invalidCutoffLink ? "Срез в ссылке указан неверно. Выберите дату и время UTC." : "");
  const [point, setPoint] = useState(matchedUrl && entryUrl.get("point") || scenario.default_point || context?.point || "");
  const [cargo, setCargo] = useState(matchedUrl && entryUrl.get("cargo") || scenario.default_cargo || context?.cargo || "");
  const [lot, setLot] = useState(() => matchedUrl ? entryUrl.get("lot") ?? undefined : undefined);
  const [seasonalView, setSeasonalView] = useState(() => readSeasonalView(entryUrl));
  const [mapView, setMapView] = useState(() => readMapView(entryUrl));
  const [carrierLink, setCarrierLink] = useState(() => matchedUrl ? readCarrierLink(entryUrl) : undefined);
  const updateCarrierLink = useCallback((next?: CarrierLink) => {
    setCarrierLink(next);
    if (next?.decisionId) setMapView(current => ({ panel: current.panel }));
  }, []);
  const [outcomeRevision, setOutcomeRevision] = useState(() => matchedUrl ? entryUrl.get("outcome_revision") : null);
  const [view, setView] = useState<{ query: string; data: Snapshot }>();
  const [failed, setFailed] = useState<{ query: string; rejected: boolean }>();
  const [retry, setRetry] = useState(0);
  const [navigationTarget, setNavigationTarget] = useState<{ section: Section; openRisk?: boolean; focus?: boolean }>(() => ({
    section: ((matchedUrl || !linkedScenario) && navigation.find(item => item.id === entryUrl.get("section"))?.id) || "dispatch",
  }));
  const { section } = navigationTarget;
  const workflow = useRef<HTMLDialogElement>(null);
  const mapScreen = section === "dispatch" || section === "carrier";
  useLayoutEffect(() => {
    if (section === "carrier" && workflow.current && !workflow.current.open) workflow.current.showModal();
  }, [section]);
  const settingsDialog = useRef<HTMLDialogElement>(null);
  const sectionsDialog = useRef<HTMLDialogElement>(null);
  const overview = section === "plan" || section === "route-map" || section === "risk";
  const [basinView, setBasinView] = useState(false);
  const query = new URLSearchParams({ as_of: asOf, point, cargo }).toString();
  useEffect(() => {
    const browserQuery = new URLSearchParams(query);
    browserQuery.set("scenario", scenario.id);
    if (section !== "dispatch") browserQuery.set("section", section);
    if (section === "seasonal") setSeasonalQuery(browserQuery, seasonalView);
    if (mapView.panel) browserQuery.set("panel", mapView.panel);
    if (mapView.path) browserQuery.set("voyage", mapView.path);
    if (mapView.policy) browserQuery.set("policy", mapView.policy);
    if (lot) browserQuery.set("lot", lot);
    if (outcomeRevision) browserQuery.set("outcome_revision", outcomeRevision);
    if (carrierLink) {
      browserQuery.set("snapshot_id", carrierLink.snapshotId);
      if (carrierLink.runId) browserQuery.set("run_id", carrierLink.runId);
      if (carrierLink.decisionId) browserQuery.set("decision_id", carrierLink.decisionId);
      if (carrierLink.live) browserQuery.set("live", "1");
      if (carrierLink.previousDecision) {
        browserQuery.set("previous_snapshot_id", carrierLink.previousDecision.snapshotId);
        browserQuery.set("previous_run_id", carrierLink.previousDecision.runId);
        browserQuery.set("previous_decision_id", carrierLink.previousDecision.decisionId);
      }
    }
    history.replaceState(null, "", `?${browserQuery}`);
  }, [carrierLink, lot, mapView, outcomeRevision, query, scenario.id, section, seasonalView]);

  useEffect(() => {
    function restoreView() {
      const url = new URLSearchParams(location.search);
      if (url.get("scenario") && url.get("scenario") !== scenario.id) {
        location.reload();
        return;
      }
      const restoredDate = parseCutoff(url.get("as_of") ?? "") ?? scenario.reference_cutoffs[0] ?? "";
      setDate(restoredDate);
      setCustom(!scenario.reference_cutoffs.includes(restoredDate));
      setCutoffDraft(cutoffInput(restoredDate));
      setCutoffError("");
      setPoint(url.get("point") || scenario.default_point || context?.point || "");
      setCargo(url.get("cargo") || scenario.default_cargo || context?.cargo || "");
      setLot(url.get("lot") || undefined);
      setCarrierLink(readCarrierLink(url));
      setMapView(readMapView(url));
      setSeasonalView(readSeasonalView(url));
      setOutcomeRevision(url.get("outcome_revision"));
      settingsDialog.current?.close();
      sectionsDialog.current?.close();
      setNavigationTarget({ section: navigation.find(item => item.id === url.get("section"))?.id ?? "dispatch", focus: true });
    }
    window.addEventListener("popstate", restoreView);
    return () => window.removeEventListener("popstate", restoreView);
  }, [scenario, context]);

  const monitoringQuery = new URLSearchParams(query);
  if (carrierLink && !carrierLink.live) monitoringQuery.set("snapshot_id", carrierLink.snapshotId);
  const snapshotQuery = monitoringQuery.toString();
  const historyQuery = new URLSearchParams(snapshotQuery);
  if (outcomeRevision) historyQuery.set("outcome_revision", outcomeRevision);
  useEffect(() => {
    if (!asOf || !point || !cargo) return;
    const controller = new AbortController();
    setFailed(undefined);
    fetchSnapshot(scenario.id, snapshotQuery, controller.signal).then(data => {
      if (!controller.signal.aborted) setView({ query: snapshotQuery, data });
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setFailed({ query: snapshotQuery, rejected: error instanceof Error && error.message === "HTTP 422" });
    });
    return () => controller.abort();
  }, [scenario.id, snapshotQuery, asOf, point, cargo, retry]);

  const active = view?.query === snapshotQuery ? view.data : null;
  const snapshotError = failed?.query === snapshotQuery ? failed : undefined;
  const points = view?.data.points ?? { [point]: context?.pointLabel ?? point };
  const cargos = view?.data.cargos ?? { [cargo]: context?.cargoLabel ?? cargo };
  const pointOptions = Object.entries(points);
  const cargoOptions = Object.entries(cargos);
  const basin = seasonal === "winter" ? "Яна · Усть-Куйга — Казачье" : seasonal === "autumn" ? "Индигирка" : seasonal === "air" ? "Яна · авиационный резерв" : context?.basin ?? scenario.label;
  const selectedPath = mapView.path;
  const alternate = active?.risk?.options.find(option => option.id === selectedPath);
  const focusedLot = active ? selectedLotState(active, lot) : undefined;
  const diagnosticScope = focusedLot && focusedLot.lot_id !== active?.risk?.lot && active?.risk
    ? active.cargos[cargo] ?? cargo : undefined;

  useLayoutEffect(() => {
    if (!navigationTarget.focus) return;
    if (navigationTarget.openRisk) {
      const basis = document.querySelector<HTMLDetailsElement>("#risk-basis");
      if (basis) basis.open = true;
    }
    const destination = document.getElementById(navigationTarget.section) ?? document.getElementById("main-content");
    if (navigationTarget.section === "route-map" || navigationTarget.section === "risk") {
      destination?.scrollIntoView({ block: "start" });
    } else {
      window.scrollTo({ top: 0, behavior: "instant" });
    }
    const heading = destination?.querySelector<HTMLElement>("h1,h2");
    if (heading) {
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    }
  }, [navigationTarget]);

  function go(target: Section, openRisk = false) {
    if (target !== section) {
      const url = new URL(location.href);
      if (target === "dispatch") url.searchParams.delete("section");
      else url.searchParams.set("section", target);
      history.pushState(null, "", url);
    }
    setNavigationTarget({ section: target, focus: true, openRisk });
  }

  function changeSeasonalView(next: SeasonalView) {
    if (next.episode === seasonalView.episode && next.asOf === seasonalView.asOf) return;
    const url = new URL(location.href);
    setSeasonalQuery(url.searchParams, next);
    history.pushState(null, "", url);
    setSeasonalView(next);
  }

  function showRiskBasis() {
    go("risk", true);
  }

  function showCutoff(value: string) {
    setDate(value);
    setMapView(current => ({ panel: current.panel }));
    setOutcomeRevision(null);
    setCustom(!scenario.reference_cutoffs.includes(value));
    setCutoffDraft(cutoffInput(value));
  }

  function chooseCutoff(value: string) {
    setCutoffError("");
    setCustom(value === customCutoff);
    if (value !== customCutoff) {
      if (Date.parse(value) !== Date.parse(asOf)) setCarrierLink(current => current?.decisionId || current?.previousDecision ? { ...current, live: true } : undefined);
      showCutoff(value);
    }
  }

  const filters = <div className="filter-bar" role="group" aria-label="Срез плана">
    <Field label="Сценарий" icon="layers" value={scenario.id} onChange={id => {
      const url = new URL(location.href);
      url.search = new URLSearchParams({ scenario: id, section }).toString();
      history.pushState(null, "", url);
      onScenario(id);
    }}>{catalog.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</Field>
    <Field label="Срез, UTC" icon="calendar" value={custom ? customCutoff : asOf} onChange={chooseCutoff}>
      {scenario.reference_cutoffs.map(value => <option key={value} value={value}>{cutoffDate.format(new Date(value))} · {time(value)}</option>)}
      <option value={customCutoff}>Своё время</option>
    </Field>
    {pointOptions.length > 1 && <Field label="Пункт приёмки" icon="pin" value={point} onChange={id => {
      setPoint(id); setMapView({}); setLot(undefined); setCarrierLink(undefined); setOutcomeRevision(null);
    }}>{pointOptions.map(([id, label]) => <option key={id} value={id}>{label}</option>)}</Field>}
    {cargoOptions.length > 1 && <Field label="Груз" icon="box" value={cargo} onChange={id => {
      setCargo(id); setMapView({}); setLot(undefined); setCarrierLink(undefined); setOutcomeRevision(null);
    }}>{cargoOptions.map(([id, label]) => <option key={id} value={id}>{label}</option>)}</Field>}
    {custom && <form className="cutoff-form" noValidate onSubmit={event => {
      event.preventDefault();
      const value = parseCutoff(`${cutoffDraft}Z`);
      if (!value) {
        setCutoffError("Введите корректную дату и время UTC.");
        return;
      }
      setCutoffError("");
      chooseCutoff(value);
    }}>
      <label className="field" htmlFor="custom-cutoff">Дата и время среза, UTC</label>
      <div className="cutoff-controls">
        <input id="custom-cutoff" type="datetime-local" step="0.001" required value={cutoffDraft} aria-invalid={Boolean(cutoffError)} aria-describedby={cutoffError ? "cutoff-error" : undefined} onChange={event => {
          setCutoffDraft(event.target.value);
          setCutoffError("");
        }}/>
        <button type="submit" className="small-button">Применить</button>
      </div>
      {cutoffError && <p id="cutoff-error" className="inline-error" role="alert">{cutoffError}</p>}
    </form>}
  </div>;
  const snapshotState = <section className="panel load-panel" aria-busy={!snapshotError && Boolean(asOf && point && cargo)}>
    {!asOf || !point || !cargo ? <p role="status">Для сценария не заданы параметры среза.</p> : snapshotError?.rejected ? <p role="alert">Срез или выбранные фильтры недоступны на это время.</p> : snapshotError ? <><p role="alert">Снимок недоступен.</p><button type="button" className="button primary" onClick={() => setRetry(value => value + 1)}>Повторить</button></> : <p role="status">Загрузка снимка…</p>}
  </section>;
  const scoped = section !== "economics" && section !== "seasonal";
  const currentItem = navigation.find(item => item.id === section)!;
  const moreActive = !primaryNav.some(item => item.id === section);
  return <div className={mapScreen ? "dashboard-shell dashboard-shell--map" : "detail-shell"}>
    {mapScreen ? <header className="dashboard-topbar" inert={section === "carrier"}>
      <div className="dashboard-topbar-title">
        <button className="dashboard-brand-mark" type="button" aria-label="Все разделы" title="Все разделы" onClick={() => sectionsDialog.current?.showModal()}><Waves size={21}/></button>
        <div className="dashboard-breadcrumb"><span>Северный Альянс</span><strong>Обзор поставки</strong></div>
        <button type="button" className="dashboard-history" onClick={() => go("history")}>История и экспорт CSV</button>
      </div>
      <button type="button" className="dashboard-context-button" aria-haspopup="dialog" onClick={() => settingsDialog.current?.showModal()}>
        <CalendarDays size={18} aria-hidden/><span><strong>{points[point] ?? point} · {cargos[cargo] ?? cargo}</strong>
          <small>{season(asOf)} · {stamp(asOf)}</small></span><ChevronDown size={15} aria-hidden/>
      </button>
    </header> : <header className="shell-head">
      <div className="shell-head-inner">
        <button type="button" className="shell-home" onClick={() => go("dispatch")} aria-label="Северный Альянс — на главный экран"><Brand/></button>
        <nav className="shell-nav" aria-label="Основная навигация">
          {primaryNav.map(item => <button key={item.id} type="button" aria-current={section === item.id ? "page" : undefined} onClick={() => go(item.id)}>{item.label}</button>)}
          <button type="button" className="shell-more" data-current={moreActive || undefined} aria-haspopup="dialog" onClick={() => sectionsDialog.current?.showModal()}>
            <span>{moreActive ? currentItem.label : "Ещё"}</span><Icon name="down" size={13}/>
          </button>
        </nav>
        {scoped && <button className="shell-date" type="button" onClick={() => settingsDialog.current?.showModal()} aria-haspopup="dialog" aria-label={`Выбрать поставку и дату. Данные на ${stamp(asOf)}`}>
          <Icon name="calendar" size={16}/><span><span className="shell-date-label">Данные на </span>{stamp(asOf)}</span><Icon name="down" size={12}/>
        </button>}
      </div>
    </header>}
    <dialog ref={sectionsDialog} className="dispatch-tools-dialog shell-dialog" aria-labelledby="dispatch-sections-title">
      <header><h2 id="dispatch-sections-title">Все разделы</h2><button className="dispatch-tools-close" type="button" aria-label="Закрыть разделы" onClick={() => sectionsDialog.current?.close()}>×</button></header>
      <nav className="dispatch-sections" aria-label="Разделы диспетчерской">
        {sectionGroups.map(group => <section key={group.title}><h3>{group.title}</h3>{group.ids.map(id => {
          const item = navigation.find(entry => entry.id === id)!;
          return <button key={id} type="button" aria-current={section === id ? "page" : undefined} onClick={() => {
            sectionsDialog.current?.close();
            go(item.id);
          }}><Icon name={item.icon} size={18}/>{item.label}<Icon name="right" size={14}/></button>;
        })}</section>)}
      </nav>
    </dialog>
    <dialog ref={settingsDialog} className="dispatch-tools-dialog shell-dialog" aria-labelledby="dispatch-settings-title">
      <header><h2 id="dispatch-settings-title">Поставка и дата</h2><button className="dispatch-tools-close" type="button" aria-label="Закрыть настройки" onClick={() => settingsDialog.current?.close()}>×</button></header>
      {filters}
      <p>В расчёт входят сведения, доступные к выбранной дате и времени UTC.</p>
      <div className="voyage-actions">
        <button type="button" className="button primary" onClick={() => settingsDialog.current?.close()}>Готово</button>
        <button className="small-button" onClick={() => { settingsDialog.current?.close(); go("seasonal"); }}>Сезонные сценарии</button>
      </div>
    </dialog>
    {mapScreen ? <main className="dispatch-page" inert={section === "carrier"} aria-hidden={section === "carrier"} id="main-content" tabIndex={-1}>
      <div id="dispatch">{active ?
        <Suspense fallback={<p className="dispatch-loading" role="status">Загрузка карты…</p>}>
          <DispatchBoard key={active.snapshot_id} snapshot={active} basin={basin} lot={lot} onLot={id => { setLot(id); setMapView({ panel: "summary" }); }}
          go={go} link={carrierLink} view={section === "carrier" ? { ...mapView, panel: undefined } : mapView} change={setMapView}/>
        </Suspense>
        : <div className="dispatch-loading"><h1>Обзор поставки</h1>{snapshotState}</div>}
      </div>
    </main> : <main className="desk shell-desk" id="main-content" tabIndex={-1}>
      {scoped && <header className="page-head" id="plan">
        <p className="page-context"><Icon name="waves" size={16}/>{basin}<Icon name="right" size={13}/>План северного завоза</p>
        <div className="page-selection"><h1 tabIndex={-1}>{points[point] ?? point}</h1><span><Icon name="box" size={17}/>{cargos[cargo] ?? cargo}</span></div>
      </header>}
      {section === "seasonal" ? <div className="desk-content" id="seasonal"><SeasonalCatalog view={seasonalView} onChange={changeSeasonalView}/></div>
        : section === "diagnostics" ? <div className="desk-content">
          {active && <>
            <LotExecution snapshot={active} selectedLot={lot} onLot={setLot} showManifest/>
            <DispatcherSounding items={active.evidence}/>
          </>}
          <Diagnostics scenarioId={scenario.id} query={snapshotQuery} revision={active?.revision} originalCargo={diagnosticScope}
            onCutoff={chooseCutoff} onReplan={() => go("carrier")}/>
        </div>
        : section === "economics" ? <div className="desk-content"><PilotEconomics/></div>
        : active ? <div className="desk-content" key={query}>
        {overview && <>
          <Metrics totals={active.totals}/>
          {active.totals.gap_kg === 0 && (active.risk?.shortfall_kg ?? 0) > 0 && <p className="metrics-notice">
            К выбранной дате отставания по актам нет. По исходному маршруту к сроку поставки ожидается недовоз {tonnes(active.risk!.shortfall_kg)}.
          </p>}
          {active.risk?.shortfall_kg != null && active.risk.shortfall_kg > 0 && <button type="button" className="mobile-risk-link" onClick={() => go("risk")}>
            <Icon name="alert" size={17}/><span>Под риском к сроку <strong>{tonnes(active.risk.shortfall_kg)}</strong></span><Icon name="right" size={16}/>
          </button>}
          <div className="primary-grid" id="route-map">
            <RouteMap basin={basin} risk={active.risk} alternateOption={alternate} basinView={basinView} onBasinViewChange={setBasinView} showRisk={showRiskBasis}/>
            <RiskPanel snapshot={active} go={go}/>
          </div>
          <div className="secondary-grid">
            <Operations snapshot={active}/>
            <PublishedFacts facts={active.published_facts ?? []}/>
          </div>
        </>}
        {section === "forecast" && <>
          <StationForecast snapshot={active} onShowRisk={active.risk ? showRiskBasis : undefined}/>
          <HydroMeteo snapshot={active}/>
        </>}
        {(section === "recommendations" || section === "history") && <LotExecution snapshot={active} selectedLot={lot} onLot={setLot} showManifest/>}
        {section === "recommendations" && <><Recommendations snapshot={active} selectedPath={basinView ? undefined : selectedPath} onPreview={path => {
          setBasinView(false);
          setMapView({ path });
          go("dispatch");
        }}/><DecisionLog key={active.snapshot_id} snapshot={active}/></>}
        {section === "history" && <>
          <div className="voyage-actions">
            <button className="small-button" onClick={() => go("dispatch")}>Вернуться на карту</button>
            <button className="small-button" onClick={() => downloadHistory(active)}>Скачать историю CSV</button>
          </div>
          {carrierLink?.decisionId ? <button className="small-button" type="button" onClick={() => go("carrier")}>Открыть решение и акты</button>
            : carrierLink?.previousDecision && <a className="small-button" href={decisionUrl(carrierLink.previousDecision, scenario.id, asOf, point, cargo, lot)}>Открыть предыдущее решение и акты</a>}
          <History key={active.snapshot_id} snapshot={active} query={historyQuery.toString()} carrierLink={carrierLink}/>
        </>}
        <footer className="content-footer"><details><summary>О срезе</summary>
          <p>Версия плана <code>{active.totals.plan_version ?? "не указана"}</code></p>
          <p>Идентификатор снимка <code>{active.snapshot_id}</code></p>
          {carrierLink?.runId && <p>Связанный расчёт <code>{carrierLink.runId}</code></p>}
        </details></footer>
      </div> : snapshotState}
    </main>}
    {section === "carrier" && <dialog ref={workflow} className="dispatch-tools-dialog dispatch-workflow-dialog" aria-labelledby="workflow-title"
      onCancel={event => { event.preventDefault(); go("dispatch"); }}>
      <header><h2 id="workflow-title">Перепланирование</h2>
        <button type="button" className="small-button" aria-label="Поставка и дата" title="Поставка и дата" onClick={() => settingsDialog.current?.showModal()}><CalendarDays size={17}/><span>Поставка и дата</span></button>
        <button type="button" className="small-button" aria-label="Закрыть" onClick={() => go("dispatch")}><X size={18}/><span>Закрыть</span></button>
      </header>
      <div id="carrier" className="desk-content"><CarrierReplan
        scenarioId={scenario.id} basin={basin} point={point} pointLabel={points[point] ?? point}
        cargo={cargo} asOf={asOf} snapshot={active} snapshotUnavailable={Boolean(snapshotError)}
        preferredPolicy={mapView.policy} previewPath={mapView.path}
        lot={lot} link={carrierLink} onLot={setLot} onLink={updateCarrierLink} onCutoff={chooseCutoff}
        onOverview={() => { setMapView({ panel: "summary" }); go("dispatch"); }}
        onDiagnosis={() => go("diagnostics")} onSeasonal={() => go("seasonal")}
        onRefresh={() => setRetry(value => value + 1)}
        onAcceptance={(knownAt, lotId) => {
          if (Date.parse(knownAt) > Date.parse(asOf)) showCutoff(knownAt);
          setLot(lotId);
          setCarrierLink(current => current ? { ...current, live: true } : current);
          setRetry(value => value + 1);
        }}
      /></div>
    </dialog>}
  </div>;
}

function App() {
  const [catalog, setCatalog] = useState<Scenario[]>();
  const [chosen, setChosen] = useState(initialScenario);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setError(false);
    listScenarios(controller.signal).then(data => {
      if (!controller.signal.aborted) setCatalog(data);
    }).catch(() => {
      if (!controller.signal.aborted) setError(true);
    });
    return () => controller.abort();
  }, [retry]);
  const scenario = catalog?.find(item => item.id === chosen) ?? catalog?.find(item => item.id === yanaId) ?? catalog?.find(item => item.id === demoId) ?? catalog?.[0];
  return <>
    <a className="skip-link" href="#main-content">Перейти к содержимому</a>
    {scenario && catalog ? <Desk key={scenario.id} scenario={scenario} catalog={catalog} onScenario={setChosen}/> : <><header className="shell-head"><div className="shell-head-inner"><Brand/></div></header><main id="main-content" className="catalog-state panel" tabIndex={-1}>
      {error ? <><p role="alert">Каталог сценариев недоступен.</p><button type="button" className="button primary" onClick={() => setRetry(value => value + 1)}>Повторить</button></> : <p role="status">{catalog ? "В каталоге нет сценариев." : "Загрузка сценариев…"}</p>}
    </main></>}
  </>;
}

createRoot(document.getElementById("root")!).render(<App/>);
