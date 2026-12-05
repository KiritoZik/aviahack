import { useId, useRef, useState } from "react";
import type { Option, Risk, Snapshot } from "./contracts";
import { DispatchDecision } from "./DispatchDecision";
import { DispatchDepth, dispatchDepthMargin } from "./DispatchDepth";
import { DispatchMap } from "./DispatchMap";
import { tripLabel } from "./dispatch-presentation";
import { DispatcherSounding, EvidenceDetails, SourceLink } from "./Forecast";
import { Icon } from "./icons";
import { LotExecution } from "./LotExecution";
import { nodeLabel, number, optionStatus, rub, shortDate, stamp, time, tonnes } from "./presentation";
import "./dispatch-board.css";

type BoardProps = {
  snapshot: Snapshot;
  basin: string;
  lot?: string;
  hasDecision: boolean;
  onLot: (lot: string) => void;
  onReplan: () => void;
  onShowReserve: () => void;
  onSeasonal: () => void;
};

const signed = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1, signDisplay: "exceptZero" });
const hours = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });
const timeLabel = (instant: string) => `${shortDate(instant)} · ${time(instant)}`;

function estimate(risk: Risk, option: Option, totalKg: number | null, acceptedKg: number) {
  const baseline = risk.baseline;
  const isBaseline = baseline.id === option.id;
  const strategy = risk.strategies.find(plan => plan.path_id === option.id);
  const feasible = !isBaseline && option.status === "feasible" && option.kg > 0;
  const keepsBaseline = baseline.status === "feasible" && baseline.kg > 0;
  const projectedKg = isBaseline ? risk.expected_kg : strategy?.deadline_kg
    ?? (feasible && risk.expected_kg !== null ? risk.expected_kg + option.kg : null);
  const shortfallKg = isBaseline ? risk.shortfall_kg
    : totalKg !== null && projectedKg !== null ? Math.max(0, totalKg - projectedKg) : null;
  const remainingKg = strategy?.remaining_kg
    ?? (totalKg !== null && projectedKg !== null ? Math.max(0, totalKg - acceptedKg
      - (keepsBaseline ? baseline.kg : 0) - (feasible ? option.kg : 0)) : null);
  const costRub = isBaseline ? (keepsBaseline ? baseline.cost_rub : null) : strategy?.total_cost_rub
    ?? (feasible && risk.expected_kg !== null ? baseline.cost_rub + option.cost_rub : null);
  const arrival = isBaseline ? (keepsBaseline ? baseline.acceptance_at : null) : strategy?.final_at
    ?? (feasible && risk.expected_kg !== null ? (keepsBaseline && Date.parse(baseline.acceptance_at) > Date.parse(option.acceptance_at)
      ? baseline.acceptance_at : option.acceptance_at) : null);
  return { projectedKg, shortfallKg, remainingKg, costRub, arrival };
}

function RouteStatus({ option, margin }: { option: Option; margin: number | null }) {
  const tone = option.status === "excluded" ? "danger" : option.status === "conditional" || option.remaining_request_kg > 0 ? "warn" : "ok";
  const label = option.status === "excluded" && option.reasons.includes("Прошёл срок мобилизации")
    ? "Срок мобилизации прошёл"
    : option.status === "excluded" && margin !== null && margin < 0 ? "Недостаточная глубина"
    : option.status === "feasible" && option.remaining_request_kg > 0 ? "Ограниченная загрузка"
    : option.status === "feasible" && margin !== null && margin >= 0 ? "Достаточная глубина" : optionStatus[option.status];
  return <span className={`dispatch-route-status ${tone}`}>
    <Icon name={tone === "ok" ? "check" : "alert"} size={13}/>{label}
  </span>;
}

function BoardContent({ snapshot, basin, lot, hasDecision, onLot, onReplan, onShowReserve, onSeasonal }: BoardProps) {
  const { risk } = snapshot;
  const baseline = risk?.baseline ?? null;
  const options = risk ? [risk.baseline, ...risk.options] : [];
  const recommendedId = risk?.strategies.find(plan => plan.strategy === "deliverability")?.path_id ?? risk?.strategies[0]?.path_id;
  const initialPreview = risk?.options.find(option => option.id === recommendedId && option.status === "feasible")
    ?? risk?.options.find(option => option.status === "feasible" && option.kg > 0) ?? baseline;
  const storageKey = `arcticflow:dispatch-plan:${snapshot.snapshot_id}`;
  const [workingId, setWorkingId] = useState(() => {
    try {
      const saved = sessionStorage.getItem(storageKey);
      return options.find(option => option.id === saved && (option.id === baseline?.id || option.status === "feasible"))?.id;
    } catch {
      return undefined;
    }
  });
  const [previewId, setPreviewId] = useState(workingId ?? initialPreview?.id);
  const [decisionOpen, setDecisionOpen] = useState(false);
  const selected = options.find(option => option.id === previewId) ?? initialPreview;
  const applied = options.find(option => option.id === workingId) ?? baseline;
  const sourceDialog = useRef<HTMLDialogElement>(null);
  const sourceTrigger = useRef<HTMLButtonElement>(null);
  const sourceTitle = useId();
  const sourceId = useId();
  const decisionId = useId();
  const routesTitleId = useId();

  const lotState = snapshot.lot_states?.find(item => item.lot_id === risk?.lot);
  const lotAcceptedKg = lotState?.accepted_kg ?? snapshot.receipts.filter(r => r.kind === "final" && r.lot === risk?.lot
    && r.node === snapshot.point && r.point === snapshot.point && r.cargo === snapshot.cargo).reduce((sum, r) => sum + r.kg, 0);
  const totalKg = lotState?.obligation_kg ?? (risk && risk.expected_kg !== null && risk.shortfall_kg !== null ? risk.expected_kg + risk.shortfall_kg : null);
  const working = risk && applied ? estimate(risk, applied, totalKg, lotAcceptedKg) : null;
  const forecast = selected && risk ? estimate(risk, selected, totalKg, lotAcceptedKg) : null;
  const margin = dispatchDepthMargin(snapshot, selected);
  const timing = selected?.status === "feasible" && selected.kg > 0 ? selected.latest_start : null;
  const slack = timing ? (Date.parse(timing) - Date.parse(snapshot.as_of)) / 3_600_000 : null;
  const origin = baseline?.actions[0]?.origin;
  const point = snapshot.points[snapshot.point] ?? snapshot.point;
  const cargo = snapshot.cargos[snapshot.cargo];
  const fromNotice22 = snapshot.evidence.some(item => /глубин/i.test(item.measure) && item.source_ref.includes("rech-22"));
  const hasReservePlans = Boolean(snapshot.contingency?.plans.length && !risk?.strategies.length);
  const previewUnavailable = selected?.status !== "feasible";
  const decisionLead = hasReservePlans && previewUnavailable;

  function apply(option: Option) {
    if (option.id !== baseline?.id && option.status !== "feasible") return;
    setWorkingId(option.id);
    setPreviewId(option.id);
    setDecisionOpen(false);
    try {
      sessionStorage.setItem(storageKey, option.id);
    } catch {
      // The calculation still works when storage is disabled.
    }
  }

  return <div className="dispatch-board">
    <header className="dispatch-board-heading">
      <div>
        <h1 tabIndex={-1}>Прогноз навигации</h1>
        <p className="dispatch-board-context"><Icon name="waves" size={17}/><span>{basin === "Яна" || basin === "Индигирка" ? `Река ${basin}` : basin}</span><span className="dispatch-board-divider" aria-hidden="true">·</span><span>{origin ? `${nodeLabel(origin, snapshot.points)} → ` : ""}{point}</span>{cargo && <span className="dispatch-board-cargo">{cargo}</span>}</p>
      </div>
      <div className="carrier-replan-links">
        <button className="small-button" type="button" onClick={onSeasonal}><Icon name="calendar" size={16}/>Сезонные сценарии</button>
        <button className="dispatch-board-replan" type="button" onClick={onReplan}><Icon name="route" size={17}/>{hasDecision ? "Открыть сохранённое решение" : "Перепланировать общий рейс"}</button>
      </div>
    </header>
    <LotExecution snapshot={snapshot} selectedLot={lot} onLot={onLot}/>
    <DispatcherSounding items={snapshot.evidence}/>
    <div className="dispatch-board-workspace">
      <section className="dispatch-board-decision" aria-labelledby={`${decisionId}-title`}>
        <header><h2 id={`${decisionId}-title`}>Расчёт отдельного рейса</h2>
          {risk && <p>{cargo && `${cargo} · `}Принято {tonnes(lotAcceptedKg)}{totalKg !== null && ` из ${tonnes(totalKg)}`}</p>}
        </header>
        {selected ? <>
          <div className="dispatch-board-applied" aria-live="polite">
            <span>Рейс в расчёте <strong>{applied && tripLabel(applied)}</strong></span>
            {working?.shortfallKg != null && <span className={working.shortfallKg > 0 ? "is-risk" : undefined}>Недопоставка {tonnes(working.shortfallKg)}</span>}
          </div>
          <div id={decisionId} className="dispatch-board-preview" aria-live="polite" aria-atomic="true">
            <h3><small>{selected.id === applied?.id ? "Выбран для расчёта" : "Предпросмотр рейса"}</small>{tripLabel(selected)}</h3>
            <dl className="dispatch-board-numbers">
              <div><dt>К сроку</dt><dd>{tonnes(forecast?.projectedKg ?? null)}</dd></div>
              <div><dt>Запас глубины</dt><dd className={margin === null ? undefined : margin < 0 ? "is-risk" : "is-ready"}>{margin === null ? "—" : `${signed.format(margin)} см`}</dd></div>
              <div><dt>Приёмка, UTC</dt><dd>{forecast?.arrival ? <time dateTime={forecast.arrival}>{timeLabel(forecast.arrival)}</time> : "—"}</dd></div>
            </dl>
            {timing && slack !== null && slack >= 0 ? <p className="dispatch-board-window"><Icon name="clock" size={15}/><span>На подготовку <strong>{hours.format(slack)} ч</strong> · до <time dateTime={timing}>{timeLabel(timing)} UTC</time></span></p>
              : previewUnavailable && <p className="dispatch-board-window"><RouteStatus option={selected} margin={margin}/></p>}
            {selected.status === "feasible" && forecast?.remainingKg != null && forecast.remainingKg > 0 && <p className="dispatch-board-remainder">Остаток к перевозке {tonnes(forecast.remainingKg)}</p>}
          </div>
          <div className="dispatch-board-decision-actions">
            {decisionLead && <button className="dispatch-board-primary" type="button" onClick={onShowReserve}><Icon name="route" size={17}/>Открыть резервный план</button>}
            <button className={decisionLead ? "dispatch-board-replan" : "dispatch-board-primary"} type="button" onClick={() => setDecisionOpen(true)} aria-haspopup="dialog">
              <Icon name="switch" size={16}/>{selected.id !== applied?.id && !previewUnavailable ? "Выбрать этот рейс" : "Сменить рейс в расчёте"}
            </button>
          </div>
        </> : <p className="dispatch-board-routes-empty">Для выбранной поставки расчёт рейсов недоступен.</p>}
      </section>

      {risk && <section className="dispatch-board-routes" aria-labelledby={routesTitleId}>
        <header className="dispatch-board-routes-head">
          <h2 id={routesTitleId}>Рейсы для поставки</h2>
          <p>Срок приёмки <time dateTime={risk.deadline}>{stamp(risk.deadline)}</time></p>
        </header>
        <ul className="dispatch-route-list">
          {options.map(option => {
            const active = selected?.id === option.id;
            const summary = estimate(risk, option, totalKg, lotAcceptedKg);
            return <li key={option.id}>
              <button className="dispatch-route-button" type="button" aria-pressed={active} aria-controls={decisionId} onClick={() => setPreviewId(option.id)}>
                <i className="dispatch-route-picker" aria-hidden="true"/>
                <span className="dispatch-route-main">
                  <strong>{tripLabel(option)}{applied?.id === option.id && <small className="dispatch-route-in-plan">В расчёте</small>}</strong>
                  <RouteStatus option={option} margin={dispatchDepthMargin(snapshot, option)}/>
                </span>
                <span className="dispatch-route-value"><strong>{tonnes(summary.projectedKg)}</strong><small>К сроку</small></span>
                <span className="dispatch-route-value"><strong>{summary.costRub === null ? "—" : rub(summary.costRub)}</strong><small>Затраты</small></span>
                <Icon name="right" size={17}/>
              </button>
            </li>;
          })}
        </ul>
        {hasReservePlans && !decisionLead && <div className="dispatch-board-reserve"><button type="button" className="dispatch-tools-link" onClick={onShowReserve}>Открыть резервный план<Icon name="right" size={14}/></button></div>}
      </section>}
    </div>
    <div className="dispatch-board-grid">
      <DispatchMap snapshot={snapshot} selected={selected}/>
      <DispatchDepth snapshot={snapshot} options={options} selected={selected} onSelect={setPreviewId}/>
    </div>
    <footer className="dispatch-board-footer">
      <p>{fromNotice22 ? "Глубина — по РЕЧ-22. " : ""}Партия, флот и тарифы — учебные.</p>
      <button ref={sourceTrigger} className="dispatch-board-source-link" type="button" aria-haspopup="dialog" aria-controls={sourceId} onClick={() => sourceDialog.current?.showModal()}><Icon name="layers" size={14}/>Источники и допущения</button>
    </footer>
    <dialog ref={sourceDialog} id={sourceId} className="dispatch-board-sources" aria-labelledby={sourceTitle} onClose={() => sourceTrigger.current?.focus()}>
      <header><h2 id={sourceTitle}>Источники и допущения</h2><button className="small-button" type="button" onClick={() => sourceDialog.current?.close()} autoFocus>Закрыть</button></header>
      <p>Срез <time dateTime={snapshot.as_of}>{stamp(snapshot.as_of)}</time></p>
      {risk?.basis && <section><h3>Основания расчёта</h3><p>{risk.basis}</p></section>}
      {selected && selected.reasons.length > 0 && <section><h3>Условия рейса «{tripLabel(selected)}»</h3><ul>{selected.reasons.map(reason => <li key={reason}>{reason}</li>)}</ul></section>}
      {snapshot.evidence.map(item => <EvidenceDetails key={`${item.source_ref}/${item.measure}/${item.issued_at}/${item.period.start}`} item={item}/>)}
      {snapshot.published_facts?.map(fact => <section key={`${fact.source_ref}/${fact.scope}/${fact.measure}/${fact.as_at}`}>
        <h3>{fact.measure}</h3><p>{fact.scope} · {number.format(fact.value_t)} т · доступно с <time dateTime={fact.known_at}>{stamp(fact.known_at)}</time></p>
        <p>{fact.quality} <SourceLink source={fact.source_ref}/></p>
      </section>)}
      <section><h3>Учебные параметры</h3><p>Партия, план, условия рейсов и ставки относятся к сценарию. Итог по выбранному рейсу — расчёт к сроку. Факт отражают конечные акты приёмки.</p></section>
    </dialog>
    {decisionOpen && <DispatchDecision key={snapshot.snapshot_id} snapshot={snapshot} selected={selected} applied={applied} onApply={apply} onClose={() => setDecisionOpen(false)}/>}
  </div>;
}

export function DispatchBoard(props: BoardProps) {
  return <BoardContent key={props.snapshot.snapshot_id} {...props}/>;
}
