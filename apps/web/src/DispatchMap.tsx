import { useId, useRef } from "react";
import { yanaWaterway } from "./basin-data";
import type { Option, Snapshot } from "./contracts";
import { Icon } from "./icons";
import { modeLabel, nodeLabel, optionStatus } from "./presentation";
import "./dispatch-map.css";

type DispatchMapProps = { snapshot: Snapshot; selected: Option | null };

function MapContent({ snapshot, route, yana }: { snapshot: Snapshot; route?: Option; yana: boolean }) {
  const baseline = snapshot.risk?.baseline;
  const actions = route?.actions ?? [];
  const depthRisk = yana && snapshot.risk?.status !== "fulfilled"
    && Boolean(baseline?.reasons.some(reason => reason.includes("недостаточная глубина")));
  const alternative = Boolean(route && route.id !== baseline?.id);
  const routeLegend = alternative ? "Выбранный рейс" : "Плановый маршрут";

  return <>
    <div className={`dispatch-map-surface${yana ? "" : " dispatch-map-surface--scheme"}`}>
      {yana ? <div className="dispatch-map-art">
        <img src="/dispatch-yana-map.svg" width="740" height="310" alt="Русло Яны на участке Северный — Усть-Куйга"/>
        {depthRisk && <svg className="dispatch-map-risk" viewBox="0 0 740 310" aria-hidden="true">
          <g transform="translate(368.8 196.4)">
            <circle r="18" fill="#ac4755" fillOpacity=".13"/>
            <circle r="9.6" fill="#a33f50" stroke="white" strokeWidth="2.4"/>
            <path d="M0-4v4.2m0 2.8v.5" fill="none" stroke="white" strokeLinecap="round" strokeWidth="2.1"/>
          </g>
          <text x="376" y="174" fill="#8d3745" fontSize="13" fontWeight="680" stroke="#eaf0e3" strokeLinejoin="round" strokeWidth="4" paintOrder="stroke">Риск мелководья</text>
        </svg>}
      </div> : actions.length > 0 ? <ol className="dispatch-map-steps" aria-label="Этапы рейса">
        {actions.map((action, index) => <li key={`${action.segment}-${action.start}-${index}`}>
          <Icon name={action.operation === "transfer" ? "box" : "route"} size={16}/>
          <div>
            <span>{action.operation === "transfer" ? "Перевалка" : modeLabel[action.mode]}</span>
            <strong>{nodeLabel(action.origin, snapshot.points)}{action.origin !== action.destination && ` → ${nodeLabel(action.destination, snapshot.points)}`}</strong>
          </div>
        </li>)}
      </ol> : <p className="dispatch-map-empty">Для выбранной поставки нет схемы рейса.</p>}
    </div>
    {actions.length > 0 && <div className="dispatch-map-caption">
      <ul className="dispatch-map-legend" aria-label="Условные обозначения">
        <li><i className="dispatch-map-line" aria-hidden="true"/>{routeLegend}</li>
        {depthRisk && <li><i className="dispatch-map-dot" aria-hidden="true"/>{alternative ? "Риск для основного рейса" : "Риск мелководья"}</li>}
        {!yana && route && <li>{optionStatus[route.status]}</li>}
      </ul>
      <span>{yana ? "Схема участка" : "Схема рейса"} · без масштаба</span>
    </div>}
  </>;
}

export function DispatchMap({ snapshot, selected }: DispatchMapProps) {
  const panelTitleId = useId();
  const dialogTitleId = useId();
  const dialogId = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const closer = useRef<HTMLButtonElement>(null);
  const route = selected ?? snapshot.risk?.baseline;
  const waterLeg = route?.actions[0];
  const yana = route?.actions.length === 1 && waterLeg?.segment === yanaWaterway.segment
    && waterLeg.mode === "river" && waterLeg.origin === "severny" && waterLeg.destination === "ust-kuyga";
  const subtitle = yana ? `${yanaWaterway.label} · 126 км` : route?.label;

  function expand() {
    if (!dialog.current || dialog.current.open) return;
    dialog.current.showModal();
    closer.current?.focus();
  }

  return <section className="panel dispatch-map-card" aria-labelledby={panelTitleId}>
    <header className="dispatch-map-head">
      <div><h2 id={panelTitleId}>Маршрут поставки</h2>{subtitle && <p>{subtitle}</p>}</div>
      <button ref={opener} className="dispatch-map-icon" type="button" aria-label="Развернуть карту" title="Развернуть карту" aria-haspopup="dialog" aria-controls={dialogId} disabled={!route?.actions.length} onClick={expand}>
        <svg aria-hidden="true" viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
          <path d="M8 4H4v4m12-4h4v4M4 16v4h4m12-4v4h-4"/>
        </svg>
      </button>
    </header>
    <MapContent snapshot={snapshot} route={route} yana={yana}/>
    <dialog ref={dialog} id={dialogId} className="dispatch-map-dialog" aria-labelledby={dialogTitleId} onClose={() => opener.current?.focus()}>
      <header className="dispatch-map-head">
        <div><h2 id={dialogTitleId}>Маршрут поставки</h2>{subtitle && <p>{subtitle}</p>}</div>
        <button ref={closer} className="dispatch-map-icon" type="button" aria-label="Закрыть карту" title="Закрыть карту" onClick={() => dialog.current?.close()}>
          <svg aria-hidden="true" viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round">
            <path d="m6 6 12 12M18 6 6 18"/>
          </svg>
        </button>
      </header>
      <MapContent snapshot={snapshot} route={route} yana={yana}/>
    </dialog>
  </section>;
}
