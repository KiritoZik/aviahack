import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { ChartColumn, ClipboardList, Layers, Route, ShieldAlert, X } from "lucide-react";
import type { Snapshot } from "./contracts";
import { decisionUrl, type CarrierLink } from "./carrier-api";
import { EvidenceDetails, SourceLink } from "./Forecast";
import { selectedLotState } from "./LotExecution";
import { DispatchMap } from "./DispatchMap";
import { SeasonalEvidence } from "./SeasonalEvidence";
import { Indicators, Risks, Routes, Summary, type Destination, type PanelProps } from "./VoyagePanels";
import { planVoyage, riverChoices, useMapCalculation, voyageDetail, type MapView, type Voyage } from "./voyages";
import { number, stamp } from "./presentation";

const panels = [
  { id: "summary", label: "Сводка", icon: ClipboardList, content: Summary },
  { id: "risks", label: "Риски", icon: ShieldAlert, content: Risks },
  { id: "routes", label: "Варианты", icon: Route, content: Routes },
  { id: "metrics", label: "Показатели", icon: ChartColumn, content: Indicators },
] as const;

interface BoardProps {
  snapshot: Snapshot;
  basin: string;
  link?: CarrierLink;
  lot?: string;
  onLot: (lot: string) => void;
  go: (section: Destination) => void;
  view: MapView;
  change: (view: MapView) => void;
}

export default function DispatchBoard({ snapshot, basin, lot, onLot, link, go, view, change }: BoardProps) {
  const state = useMapCalculation(snapshot, link);
  const { episode, calculation, saved } = state;
  const [manualIce, setManualIce] = useState<string>();
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const sourceDialog = useRef<HTMLDialogElement>(null);
  const toolbar = useRef<HTMLDivElement>(null);
  const board = useRef<HTMLDivElement>(null);
  const drawer = useRef<HTMLElement>(null);
  const panelId = useId();
  const titleId = useId();
  const active = panels.find(item => item.id === view.panel);
  const current = selectedLotState(snapshot, lot);
  const original = snapshot.scheduled_voyages?.find(row => row.lot === current?.lot_id && row.baseline);
  const voyages = calculation && calculation.status !== "conditional"
    ? [calculation.baseline, ...calculation.plans].map(planVoyage) : riverChoices(snapshot);
  const recommended = voyages.find(item => item.id === snapshot.risk?.strategies[0]?.path_id);
  const policy = view.policy ?? saved?.strategy ?? (episode === "autumn" ? "direct_cost" : "critical");
  const preview = voyages.find(item => item.id === view.path);
  const retained = saved && planVoyage(saved);
  const selected = preview ?? retained ?? voyages.find(item => item.id === policy) ?? voyages[0];
  const assigned = selected?.plan && [...selected.plan.moves, ...(selected.plan.retained_moves ?? [])]
    .filter(move => move.assignments.some(item => item.lot === current?.lot_id)).flatMap(move => move.actions ?? []);
  const focused = assigned?.length ? assigned : selected?.actions;
  const useSelected = !!focused?.length && (current?.lot_id === snapshot.risk?.lot || !!episode || !!preview || !!assigned?.length);
  const actions = useSelected ? focused : original?.actions ?? [];
  const routeTitle = useSelected ? selected?.option?.label ?? selected?.label : original?.label;
  const riskSegment = snapshot.risk?.status !== "fulfilled" && snapshot.risk?.shortfall_kg
    ? snapshot.risk.segment : calculation?.trips.flatMap(trip => trip.leg_limits ?? [])
      .find(limit => limit.status === "unknown" || limit.max_kg === 0)?.segment;
  function close() {
    toolbar.current?.querySelector<HTMLButtonElement>('[aria-expanded="true"]')?.focus({ preventScroll: true });
    change({ ...view, panel: undefined });
  }
  useEffect(() => {
    function escape(event: KeyboardEvent) {
      if (active && event.key === "Escape" && !event.defaultPrevented && !document.querySelector("dialog[open]")) close();
    }
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  });
  useLayoutEffect(() => {
    const root = board.current!;
    const panel = drawer.current!;
    const inspector = root.querySelector<HTMLElement>(".atlas-details")!;
    const extras = root.querySelector<HTMLElement>(".atlas-map-extras")!;
    panel.scrollTop = 0;
    // Evaluate controls at their resting positions so a shift cannot oscillate.
    function arrange() {
      const bottom = root.getBoundingClientRect().bottom;
      function overlaps(frame: DOMRect, item: HTMLElement) {
        const offset = parseFloat(getComputedStyle(item).getPropertyValue("--map-rest-bottom"));
        const end = bottom - offset;
        return frame.height > 0 && frame.top < end && frame.bottom > end - item.offsetHeight;
      }
      const bounds = panel.getBoundingClientRect();
      root.toggleAttribute("data-shift-utilities", Array.from(root.querySelectorAll<HTMLElement>("[data-map-utility]")).some(el => overlaps(bounds, el)));
      root.toggleAttribute("data-shift-extras", getComputedStyle(inspector).visibility === "visible" && overlaps(inspector.getBoundingClientRect(), extras));
    }
    const observer = new ResizeObserver(arrange);
    for (const element of [root, panel, inspector, extras]) observer.observe(element);
    root.addEventListener("toggle", arrange, true);
    arrange();
    return () => { root.removeEventListener("toggle", arrange, true); observer.disconnect(); };
  }, [active, view.path, selected?.id]);
  function choose(voyage: Voyage) {
    change({ path: voyage.id, policy: voyage.plan?.strategy, panel: "routes" });
    go("carrier");
  }
  const props: PanelProps = {
    snapshot, lot, onLot, actions, state, go, basin, link, selected, voyages,
    showOnMap: item => change({ path: item.id, policy: item.plan?.strategy, panel: active?.id === "metrics" ? "metrics" : undefined }),
    choose, recommended, manualIce, setManualIce, preview,
    showSources: () => { setSourcesOpen(true); sourceDialog.current?.showModal(); },
  };
  const river = episode === "autumn" || basin === "Индигирка" ? "Индигирка" : "Яна";
  return <div className="dispatch-board" ref={board}>
    <DispatchMap key={[selected?.id, view.path, current?.lot_id].join("/")} actions={actions} basin={river}
      preview={!!preview} title={routeTitle} riskSegment={riskSegment}
      alternative={!!preview && preview.id !== voyages[0]?.id}
      detail={selected && useSelected ? voyageDetail(selected) : undefined} onRisk={() => change({ ...view, panel: "risks" })}
      onPick={() => { if (active && matchMedia("(max-width: 830px)").matches) change({ ...view, panel: undefined }); }}/>
    <div className="map-dashboard">
      <div ref={toolbar} className="map-dashboard-toolbar" role="group" aria-label="Панели диспетчерской">
        {panels.map(({ id, label, icon: Symbol }) => <button key={id} type="button" data-panel={id}
          aria-expanded={id === view.panel} aria-controls={panelId} onClick={() => change({ ...view, panel: id === view.panel ? undefined : id })}>
          <Symbol size={18} aria-hidden/><span>{label}</span>
        </button>)}
      </div>
      <section className="map-dashboard-panel" ref={drawer} id={panelId} hidden={!active} aria-labelledby={titleId}>
        <header className="map-dashboard-panel-header">
          <h2 id={titleId}>{active?.label}</h2>
          <button type="button" onClick={close} aria-label="Свернуть панель"><X size={20}/></button>
        </header>
        {active && <div className="map-dashboard-content">
          {state.pending && <p role="status">Получаем расчёт рейса…</p>}
          {state.error && <p role="alert">{state.error} <button className="small-button" onClick={state.retry}>Повторить</button></p>}
          <active.content {...props}/>
          {link?.previousDecision && !link.decisionId && <a className="small-button" href={decisionUrl(link.previousDecision, snapshot.scenario_id,
            snapshot.as_of, snapshot.point, snapshot.cargo, lot)}>Открыть предыдущее решение и акты</a>}
        </div>}
      </section>
    </div>
    <footer className="dispatch-board-footer" data-map-utility="">
      <button type="button" className="dispatch-board-source-link" aria-haspopup="dialog" onClick={props.showSources}>
        <Layers size={14}/><span className="atlas-utility-label">Источники и допущения</span>
      </button>
    </footer>
    <dialog ref={sourceDialog} className="dispatch-board-sources" aria-label="Источники и допущения" onClose={() => setSourcesOpen(false)}>
      {sourcesOpen && <>
      <header><h2>Источники и допущения</h2><button className="small-button" onClick={() => sourceDialog.current?.close()}>Закрыть</button></header>
      <p>Данные к {stamp(snapshot.as_of)}</p>
      {episode && <SeasonalEvidence episode={episode} asOf={snapshot.as_of} {...state.evidenceAccess}/>}
      {snapshot.risk && <section><h3>Основания расчёта</h3><p>{snapshot.risk.basis}</p></section>}
      {selected && selected.reasons.length > 0 && <section><h3>Условия рейса «{selected.label}»</h3>
        <ul>{selected.reasons.map((reason, i) => <li key={i}>{reason}</li>)}</ul></section>}
      {snapshot.evidence.map((item,i) => <EvidenceDetails key={i} item={item}/>)}
      {snapshot.published_facts?.map(fact => <section key={fact.source_ref + fact.scope + fact.measure + fact.as_at}>
        <h3>{fact.measure}</h3><p>{fact.scope} · {number.format(fact.value_t)} т · доступно с {stamp(fact.known_at)}</p>
        <p>{fact.quality} <SourceLink source={fact.source_ref}/></p>
      </section>)}
      <section><h3>Параметры перевозки</h3><p>Заявки, ресурсы и ставки заданы сценарием. Факт исполнения учитывается при конечной приёмке.</p></section>
      </>}
    </dialog>
  </div>;
}
