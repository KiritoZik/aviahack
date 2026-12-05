import { useEffect, useState, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { demoId, fetchEvaluation, fetchSnapshot, listScenarios } from "./api";
import type { Evaluation, PublishedFact, Scenario, Snapshot, Totals } from "./contracts";
import { Recommendations } from "./Recommendations";
import { EvidenceDetails, Forecast } from "./Forecast";
import { Icon, type IconName } from "./icons";
import { date, nodeLabel, number, riskStatus, rub, stamp, strategyLabel, tonnes, yanaId, scenarioContext } from "./presentation";
import { RouteMap } from "./RouteMap";
import "./styles.css";

const initialUrl = new URLSearchParams(location.search);
const initialScenario = initialUrl.get("scenario") === "yana-food-v1" ? yanaId : initialUrl.get("scenario");
const navigation = [
  { id: "plan", label: "План завоза", icon: "overview" },
  { id: "risk", label: "Анализ риска", icon: "alert" },
  { id: "forecast", label: "Прогноз по реке", icon: "chart" },
  { id: "recommendations", label: "Рекомендации", icon: "route" },
  { id: "history", label: "Исторический исход", icon: "history" },
] as const;
type Section = typeof navigation[number]["id"];

function Field({ label, icon, value, onChange, children }: { label: string; icon: IconName; value: string; onChange: (value: string) => void; children: ReactNode }) {
  return <label className="field"><span>{label}</span><span className="select-wrap"><Icon name={icon} size={17}/><select value={value} onChange={event => onChange(event.target.value)}>{children}</select><Icon name="down" size={14}/></span></label>;
}

function Metrics({ totals }: { totals: Totals }) {
  const { season_kg: season, due_kg: due, accepted_kg: accepted, gap_kg: gap, remaining_kg: remaining } = totals;
  const progress = accepted !== null && season !== null && season > 0 ? accepted / season * 100 : null;
  const delay = gap !== null && due !== null && due > 0 ? gap / due * 100 : null;
  const cards: { label: string; value: number | null; note: string; icon: IconName; tone: string }[] = [
    { label: "План сезона", value: season, note: remaining === null ? "Объём на навигацию" : `Осталось ${tonnes(remaining)}`, icon: "box", tone: "blue" },
    { label: "План к дате", value: due, note: "Календарное обязательство", icon: "calendar", tone: "blue" },
    { label: "Принято к дате", value: accepted, note: progress === null ? "Конечная приёмка" : `${number.format(progress)}% плана сезона`, icon: "check", tone: "green" },
    { label: "Отставание к дате", value: gap, note: delay === null ? "По календарному плану" : `${number.format(delay)}% обязательства к дате`, icon: "clock", tone: gap !== null && gap > 0 ? "amber" : "neutral" },
  ];
  return <section className="shipment-metrics" aria-labelledby="metrics-title">
    <div className="metric-heading"><h2 id="metrics-title">Исполнение плана к выбранной дате</h2><span className="badge neutral">Сценарные данные</span></div>
    <dl className="metric-grid">
    {cards.map(({ label, value, note, icon, tone }) => <div className={`metric metric-${tone}`} key={label}>
      <dt>{label}<span className={`heading-icon ${tone}`}><Icon name={icon} size={18}/></span></dt>
      <dd><span className="metric-value">{value === null ? "—" : <>{number.format(value / 1000)} <small>т</small></>}</span><span className="metric-note">{value === null ? "Нет данных" : note}</span></dd>
    </div>)}
    </dl>
  </section>;
}

function PublishedFacts({ facts }: { facts: PublishedFact[] }) {
  const groups = new Map<string, PublishedFact[]>();
  for (const fact of facts) {
    const group = groups.get(fact.scope) ?? [];
    group.push(fact);
    groups.set(fact.scope, group);
  }
  return <section className="panel published-panel" aria-labelledby="published-title">
    <div className="panel-header">
      <div className="panel-title"><span className="heading-icon blue"><Icon name="document"/></span><h2 id="published-title">Опубликованные план и факт</h2></div>
      {facts.length > 0 && <span className="badge blue">Официальные сведения</span>}
    </div>
    <div className="panel-body">
      {facts.length === 0 ? <p className="muted">Для этого среза нет опубликованных показателей.</p> : [...groups].map(([scope, rows]) => <div className="published-scope" key={scope}>
        <h3>{scope}</h3>
        <ul>{rows.map((fact, index) => <li key={`${fact.measure}-${fact.as_at}-${index}`}>
          <span>{fact.measure}</span>
          <strong>{number.format(fact.value_t)} т</strong>
          <span className="published-dates">На <time dateTime={fact.as_at}>{date(fact.as_at)}</time><br/>Доступно с <time dateTime={fact.known_at}>{stamp(fact.known_at)}</time></span>
          {/^https?:\/\//i.test(fact.source_ref) ? <a href={fact.source_ref} className="source-link" target="_blank" rel="noreferrer" aria-label={`Источник: ${fact.measure}, ${scope}`}>Источник <Icon name="external" size={14}/></a> : <span className="published-source">{fact.source_ref}</span>}
        </li>)}</ul>
        {[...new Set(rows.map(fact => fact.quality).filter(Boolean))].map(quality => <p className="published-qualifier" key={quality}>{quality}</p>)}
      </div>)}
    </div>
  </section>;
}

function RiskPanel({ snapshot, go }: { snapshot: Snapshot; go: (section: Section) => void }) {
  const { risk } = snapshot;
  const tone = risk?.status === "fulfilled" ? "green" : risk ? "amber" : "neutral";
  return <section className="panel risk-panel" id="risk" aria-labelledby="risk-title">
    <div className="panel-header"><div className="panel-title"><span className={`heading-icon ${tone}`}><Icon name="alert"/></span><div><h2 id="risk-title" tabIndex={-1}>Риск поставки</h2><p>{risk ? `Поставка ${risk.shipment_id}` : "Выбранный срез"}</p></div></div></div>
    <div className="panel-body">
      {risk ? <>
        <div className={`risk-hero ${tone}`}><span>Недопоставка к сроку</span><strong>{tonnes(risk.shortfall_kg)}</strong><span className={`badge ${tone}`}><i/>{riskStatus[risk.status]}</span></div>
        <dl className="risk-facts">
          <div><dt>Примут без корректировки</dt><dd>{tonnes(risk.expected_kg)}</dd></div>
          <div><dt>Дедлайн</dt><dd>{stamp(risk.deadline)}</dd></div>
          <div><dt>Решение о мобилизации</dt><dd>{stamp(risk.latest_start)}</dd></div>
          {risk.slack_h !== null && <div><dt>{risk.slack_h < 0 ? "Срок мобилизации истёк" : "Запас на действие"}</dt><dd>{number.format(Math.abs(risk.slack_h))} ч</dd></div>}
        </dl>
        <details className="detail risk-basis" id="risk-basis"><summary>Участок и основания риска</summary><p><strong>{risk.segment}</strong></p><p>{risk.basis}</p>
          {risk.baseline.reasons.length > 0 && <ul className="compact-list">{risk.baseline.reasons.map((item, index) => <li key={index}>{item}</li>)}</ul>}
          {risk.missing.length > 0 && <ul className="compact-list">{risk.missing.map((item, index) => <li key={index}>{item}</li>)}</ul>}
          {risk.source_refs.length > 0 && <ul className="compact-list">{risk.source_refs.map(source => <li key={source}>{/^https?:\/\//i.test(source) ? <a href={source} target="_blank" rel="noreferrer">{source}</a> : source}</li>)}</ul>}
        </details>
        <button type="button" className={`button risk-button ${risk.strategies.length ? "primary" : "secondary"}`} onClick={() => go("recommendations")}>
          {risk.strategies.length ? "Сравнить варианты" : "Посмотреть ограничения"}<Icon name="arrow" size={18}/>
        </button>
      </> : <p className="muted">Расчёт риска для выбранной точки и груза отсутствует.</p>}
    </div>
  </section>;
}

function Operations({ snapshot }: { snapshot: Snapshot }) {
  const { receipts, totals } = snapshot;
  const due = totals.due_kg;
  const accepted = totals.accepted_kg;
  const progress = due !== null && due > 0 && accepted !== null ? accepted / due * 100 : null;
  return <section className="panel operations-panel" aria-labelledby="operations-title">
    <div className="panel-header"><div className="panel-title"><span className="heading-icon blue"><Icon name="document"/></span><div><h2 id="operations-title">План и факт</h2><p>Операции к {date(snapshot.as_of)}</p></div></div></div>
    <div className="panel-body">
      {totals.missing_reason && <p className="muted">{totals.missing_reason}</p>}
      {progress !== null && <div className="acceptance-progress"><div><span>Конечная приёмка</span><strong>{tonnes(accepted)} из {tonnes(due)}</strong></div><progress value={Math.min(progress, 100)} max={100} aria-label={`Приёмка: ${number.format(progress)}% плана к дате`}/></div>}
      {receipts.length > 0 ? <ol className="receipts">{receipts.slice().sort((a, b) => Date.parse(b.occurred_at) - Date.parse(a.occurred_at)).map(receipt => <li key={`${receipt.act_id}-${receipt.lot}-${receipt.kind}`}>
        <span className={`heading-icon ${receipt.kind === "final" ? "green" : "blue"}`}><Icon name={receipt.kind === "final" ? "check" : "route"} size={17}/></span><div><strong>{receipt.kind === "final" ? "Принято получателем" : "Передано на перевалку"}</strong><span>{nodeLabel(receipt.node, snapshot.points)} · акт {receipt.act_id}</span><span>{stamp(receipt.occurred_at)} · известно с {stamp(receipt.known_at)}</span></div><strong>{tonnes(receipt.kg)}</strong>
      </li>)}</ol> : <p className="muted">Операции по выбранной точке и грузу отсутствуют.</p>}
    </div>
  </section>;
}

function History({ snapshot, query, open, onOpen }: { snapshot: Snapshot; query: string; open: boolean; onOpen: () => void }) {
  const [result, setResult] = useState<Evaluation>();
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setFailed(false);
    fetchEvaluation(snapshot.scenario_id, query, controller.signal).then(result => {
      if (!controller.signal.aborted) setResult(result);
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, [open, query, retry, snapshot.scenario_id]);
  return <section className="panel history-panel" id="history" aria-labelledby="history-title">
    <div className="panel-header"><div className="panel-title"><span className="heading-icon blue"><Icon name="history"/></span><div><h2 id="history-title" tabIndex={-1}>Исторический исход</h2><p>Ретроспектива среза от {stamp(snapshot.as_of)}</p></div></div>
      {!open && <button type="button" className="small-button" onClick={onOpen}>Показать исход<Icon name="down" size={16}/></button>}
    </div>
    {open && <div className="panel-body">
      {failed ? <p role="alert" className="inline-error">Не удалось загрузить исход. <button type="button" className="small-button" onClick={() => setRetry(value => value + 1)}>Повторить</button></p> : result ? <>
        <p className="muted">{result.comparison_basis}</p>
        <div className="history-results">
          <div><h3>Без корректировки · модель</h3><strong>{tonnes(result.baseline_kg)}</strong><p>Ожидаемая приёмка к сроку</p></div>
          <div><h3>С корректировкой · модель</h3>{result.alternatives.length > 0 ? <dl className="short-data">{result.alternatives.map(strategy => <div key={strategy.strategy}><dt>{strategyLabel[strategy.strategy]}</dt><dd>{tonnes(strategy.deadline_kg)} · {rub(strategy.total_cost_rub)}</dd></div>)}</dl> : <p>Сопоставимых вариантов нет.</p>}</div>
        </div>
        {(result.observed?.length ?? 0) > 0 && <>
          <h3 className="subheading">Исторические публикации, известные к срезу</h3>
          {result.observed?.map((item, index) => <EvidenceDetails key={`${item.source_ref}-${index}`} item={item}/>)}
        </>}
        <h3 className="subheading">Публикации после среза</h3>
        {result.later.length > 0 ? result.later.map((item, index) => <EvidenceDetails key={`${item.source_ref}-${index}`} item={item}/>) : <p className="muted">Поздние публикации по сценарию отсутствуют.</p>}
      </> : <p role="status" className="muted">Загрузка исторического исхода…</p>}
    </div>}
  </section>;
}

function Desk({ scenario, catalog, onScenario }: { scenario: Scenario; catalog: Scenario[]; onScenario: (id: string) => void }) {
  const context = scenarioContext[scenario.id];
  const matchedUrl = initialScenario === scenario.id;
  const initialCutoff = matchedUrl ? initialUrl.get("as_of") : null;
  const [asOf, setDate] = useState(scenario.reference_cutoffs.find(value => value === initialCutoff) ?? scenario.reference_cutoffs[0] ?? "");
  const [point, setPoint] = useState(matchedUrl && initialUrl.get("point") || context?.point || "");
  const [cargo, setCargo] = useState(matchedUrl && initialUrl.get("cargo") || context?.cargo || "");
  const [view, setView] = useState<{ query: string; data: Snapshot }>();
  const [failed, setFailed] = useState("");
  const [retry, setRetry] = useState(0);
  const [section, setSection] = useState<Section>("plan");
  const [historyOpen, setHistoryOpen] = useState(false);
  const [basinView, setBasinView] = useState(false);
  const [preview, setPreview] = useState<{ query: string; path: string }>();
  const query = new URLSearchParams({ as_of: asOf, point, cargo }).toString();
  useEffect(() => {
    if (!asOf || !point || !cargo) return;
    const controller = new AbortController();
    const browserQuery = new URLSearchParams(query);
    browserQuery.set("scenario", scenario.id);
    history.replaceState(null, "", `?${browserQuery}`);
    setFailed("");
    fetchSnapshot(scenario.id, query, controller.signal).then(data => {
      if (!controller.signal.aborted) setView({ query, data });
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(query);
    });
    return () => controller.abort();
  }, [scenario.id, query, asOf, point, cargo, retry]);

  const active = view?.query === query ? view.data : null;
  const points = view?.data.points ?? { [point]: context?.pointLabel ?? point };
  const cargos = view?.data.cargos ?? { [cargo]: context?.cargoLabel ?? cargo };
  const basin = context?.basin ?? scenario.label;
  const selectedPath = preview?.query === query ? preview.path : undefined;
  const alternate = active?.risk?.options.find(option => option.id === selectedPath);

  function go(target: Section) {
    setSection(target);
    if (target === "history") setHistoryOpen(true);
    const destination = document.getElementById(target);
    destination?.scrollIntoView();
    destination?.querySelector<HTMLElement>("h1,h2")?.focus({ preventScroll: true });
  }
  return <div className="workspace">
    <nav className="sidebar" aria-label="Разделы диспетчерской">
      <span className="nav-caption">Рабочие разделы</span>
      {navigation.map(item => <button key={item.id} type="button" className={`nav-item ${section === item.id ? "active" : ""}`} aria-current={section === item.id ? "location" : undefined} onClick={() => go(item.id)} disabled={item.id !== "plan" && !active}><Icon name={item.icon} size={19}/><span>{item.label}</span></button>)}
      <div className="sidebar-footer"><div><Icon name="waves" size={18}/><span>Северный завоз</span></div><a href="/api/docs">Документация API <Icon name="external" size={14}/></a></div>
    </nav>
    <main className="desk" id="main-content">
      <header className="page-head" id="plan"><div><div className="breadcrumb"><span>Мониторинг</span><Icon name="right" size={13}/><span>{basin}</span></div><h1 tabIndex={-1}>План северного завоза</h1><p>{points[point] ?? point} <span>·</span> {cargos[cargo] ?? cargo}</p></div></header>
      <div className="filter-bar" aria-label="Контекст среза">
        <Field label="Сценарий" icon="layers" value={scenario.id} onChange={onScenario}>{catalog.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</Field>
        <Field label="Срез, UTC" icon="calendar" value={asOf} onChange={setDate}>{scenario.reference_cutoffs.map(value => <option key={value} value={value}>{stamp(value).replace(" UTC", "")}</option>)}</Field>
        <Field label="Пункт приёмки" icon="pin" value={point} onChange={setPoint}>{Object.entries(points).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</Field>
        <Field label="Груз" icon="box" value={cargo} onChange={setCargo}>{Object.entries(cargos).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</Field>
      </div>
      {active ? <div className="desk-content" key={query}>
        <Metrics totals={active.totals}/>
        <PublishedFacts facts={active.published_facts ?? []}/>
        <div className="primary-grid" id="route-map">
          <RouteMap basin={basin} risk={active.risk} alternateOption={alternate} basinView={basinView} onBasinViewChange={setBasinView} showRisk={() => {
            const basis = document.querySelector<HTMLDetailsElement>("#risk-basis");
            if (basis) basis.open = true;
            go("risk");
          }}/>
          <RiskPanel snapshot={active} go={go}/>
        </div>
        <div className="secondary-grid"><Forecast items={active.evidence}/><Operations snapshot={active}/></div>
        <Recommendations snapshot={active} selectedPath={basinView ? undefined : selectedPath} onPreview={path => { setPreview({ query, path }); setBasinView(false); }}/>
        <History snapshot={active} query={query} open={historyOpen} onOpen={() => setHistoryOpen(true)}/>
        <footer className="content-footer"><span>{active.totals.plan_version ? <>Версия плана <code>{active.totals.plan_version}</code></> : "Версия плана отсутствует"}</span><span>Синтетический срез <code>{active.snapshot_id}</code></span></footer>
      </div> : <section className="panel load-panel" aria-busy={failed !== query && Boolean(asOf && point && cargo)}>
        {!asOf || !point || !cargo ? <p role="status">Для сценария не заданы параметры среза.</p> : failed === query ? <><p role="alert">Снимок недоступен.</p><button type="button" className="button primary" onClick={() => setRetry(value => value + 1)}>Повторить</button></> : <p role="status">Загрузка снимка…</p>}
      </section>}
    </main>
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
    <a className="skip-link" href="#main-content">Перейти к плану</a>
    <header className="topbar"><div className="brand"><div className="brand-mark"><Icon name="waves" size={26}/></div><strong>ArcticFlow</strong><span>Диспетчерская</span></div><div className="topbar-meta"><span className="badge blue"><i/>Режим наблюдения</span><span className="timezone"><Icon name="clock" size={16}/>UTC</span></div></header>
    {scenario && catalog ? <Desk key={scenario.id} scenario={scenario} catalog={catalog} onScenario={setChosen}/> : <main id="main-content" className="catalog-state panel">
      {error ? <><p role="alert">Каталог сценариев недоступен.</p><button type="button" className="button primary" onClick={() => setRetry(value => value + 1)}>Повторить</button></> : <p role="status">{catalog ? "В каталоге нет сценариев." : "Загрузка сценариев…"}</p>}
    </main>}
  </>;
}

createRoot(document.getElementById("root")!).render(<App/>);
