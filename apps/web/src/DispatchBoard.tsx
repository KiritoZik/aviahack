import { useId, useRef, useState, type ReactNode } from "react";
import type { Option, Risk, Snapshot } from "./contracts";
import { DispatchDecision } from "./DispatchDecision";
import { DispatchDepth, dispatchDepthMargin } from "./DispatchDepth";
import { DispatchMap } from "./DispatchMap";
import { tripLabel } from "./dispatch-presentation";
import { EvidenceDetails, SourceLink } from "./Forecast";
import { Icon, type IconName } from "./icons";
import { nodeLabel, number, optionStatus, rub, shortDate, stamp, time, tonnes } from "./presentation";
import "./dispatch-board.css";

type BoardProps = { snapshot: Snapshot; basin: string; controls: ReactNode; onReplan: () => void; onShowReserve: () => void };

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

function Metric({ icon, label, value, unit, note, tone }: {
  icon: IconName; label: string; value: string; unit?: string; note: string; tone?: string;
}) {
  return <article className={`dispatch-metric${tone ? ` ${tone}` : ""}`}>
    <header><Icon name={icon} size={17}/><span>{label}</span></header>
    <div><strong>{value}{unit && <small>{unit}</small>}</strong><span>{note}</span></div>
  </article>;
}

function RouteStatus({ option, margin }: { option: Option; margin: number | null }) {
  const tone = option.status === "excluded" ? "danger" : option.status === "conditional" || option.remaining_request_kg > 0 ? "warn" : "ok";
  const label = option.status === "excluded" && option.reasons.includes("Прошёл срок мобилизации")
    ? "Срок мобилизации прошёл"
    : option.status === "excluded" && margin !== null && margin < 0 ? "Недостаточная глубина"
    : option.status === "feasible" && option.remaining_request_kg > 0 ? "Ограниченная загрузка"
    : option.status === "feasible" && margin !== null && margin >= 0 ? "Достаточная глубина" : optionStatus[option.status];
  return <span className={`dispatch-route-status ${tone}`} title={option.reasons.join(". ") || undefined}>
    <Icon name={tone === "ok" ? "check" : "alert"} size={13}/>{label}
  </span>;
}

function BoardContent({ snapshot, basin, controls, onReplan, onShowReserve }: BoardProps) {
  const { risk } = snapshot;
  const baseline = risk?.baseline ?? null;
  const options = risk ? [risk.baseline, ...risk.options] : [];
  const recommendedId = risk?.strategies.find(plan => plan.strategy === "deliverability")?.path_id ?? risk?.strategies[0]?.path_id;
  const initialPreview = risk?.options.find(option => option.id === recommendedId && option.status === "feasible")
    ?? risk?.options.find(option => option.status === "feasible" && option.kg > 0) ?? baseline;
  const storageKey = `arcticflow:dispatch-plan:${snapshot.snapshot_id}`;
  const [previewId, setPreviewId] = useState(initialPreview?.id);
  const [workingId, setWorkingId] = useState(() => {
    try {
      const saved = sessionStorage.getItem(storageKey);
      return options.find(option => option.id === saved && (option.id === baseline?.id || option.status === "feasible"))?.id;
    } catch {
      return undefined;
    }
  });
  const [decisionOpen, setDecisionOpen] = useState(false);
  const selected = options.find(option => option.id === previewId) ?? initialPreview;
  const applied = options.find(option => option.id === workingId) ?? baseline;
  const sourceDialog = useRef<HTMLDialogElement>(null);
  const sourceTitle = useId();
  const sourceId = useId();

  const lotAcceptedKg = snapshot.receipts.filter(r => r.kind === "final" && r.lot === risk?.lot
    && r.node === snapshot.point && r.point === snapshot.point && r.cargo === snapshot.cargo).reduce((sum, r) => sum + r.kg, 0);
  const totalKg = risk && risk.expected_kg !== null && risk.shortfall_kg !== null ? risk.expected_kg + risk.shortfall_kg : null;
  const working = risk && applied ? estimate(risk, applied, totalKg, lotAcceptedKg) : null;
  const margin = dispatchDepthMargin(snapshot, applied);
  const workName = applied ? tripLabel(applied) : "Оценка недоступна";
  const timing = applied && applied.id !== baseline?.id ? applied.latest_start : risk?.latest_start;
  const slack = timing ? (Date.parse(timing) - Date.parse(snapshot.as_of)) / 3_600_000 : null;
  const shortfall = working?.shortfallKg ?? null;
  const pending = working?.remainingKg;
  const origin = selected?.actions[0]?.origin ?? baseline?.actions[0]?.origin;
  const point = snapshot.points[snapshot.point] ?? snapshot.point;
  const latestNote = slack === null ? (risk?.status === "fulfilled" ? "Обязательство покрыто" : "Срок не определён")
    : slack < 0 ? "Окно мобилизации прошло" : "До начала подготовки";
  const cargo = snapshot.cargos[snapshot.cargo];
  const fromNotice22 = snapshot.evidence.some(item => /глубин/i.test(item.measure) && item.source_ref.includes("rech-22"));
  const hasReservePlans = Boolean(snapshot.contingency?.plans.length && !risk?.strategies.length);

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
        <div className="dispatch-brand"><Icon name="waves" size={16}/>Северный Альянс</div>
        <h1 tabIndex={-1}>Прогноз навигации</h1>
        <p className="dispatch-board-context"><Icon name="waves" size={16}/><span>{basin === "Яна" || basin === "Индигирка" ? `Река ${basin}` : basin}</span><span className="dispatch-board-divider" aria-hidden="true">/</span><span>{origin ? `${nodeLabel(origin, snapshot.points)} → ` : ""}{point}</span></p>
        <p className="dispatch-board-mobile-date">Срез <time dateTime={snapshot.as_of}>{stamp(snapshot.as_of)}</time></p>
      </div>
      <div className="dispatch-heading-actions">
      <button className="dispatch-board-replan" type="button" onClick={onReplan}><Icon name="route" size={17}/>Перепланировать общий рейс</button>
      <button className="dispatch-board-primary" type="button" onClick={() => setDecisionOpen(true)} disabled={!baseline} aria-haspopup="dialog">
        <Icon name="switch" size={17}/>Изменить решение
      </button>
      </div>
    </header>
    <section className="dispatch-metrics" aria-label="Показатели рабочего плана" aria-live="polite">
      <Metric icon="alert" label="Запас глубины" value={margin === null ? "—" : signed.format(margin)} unit={margin === null ? undefined : "см"} note={applied ? `В плане · ${workName}` : workName} tone={margin === null ? undefined : margin < 0 ? "danger" : "ok"}/>
      <Metric icon="box" label="Груз под риском" value={shortfall === null ? "—" : number.format(shortfall / 1000)} unit={shortfall === null ? undefined : "т"}
        note={pending !== undefined && pending !== null && pending !== shortfall ? `Остаток к перевозке ${tonnes(pending)}` : totalKg === null ? "К сроку приёмки" : `из ${tonnes(totalKg)}${cargo ? ` · ${cargo.toLowerCase()}` : ""}`}/>
      <Metric icon="clock" label={slack !== null && slack < 0 ? "Окно пропущено" : "Окно решения"} value={slack === null ? "—" : hours.format(Math.abs(slack))} unit={slack === null ? undefined : "ч"} note={latestNote} tone="warn"/>
    </section>
    <div className="dispatch-board-grid">
      <DispatchMap snapshot={snapshot} selected={selected}/>
      <DispatchDepth snapshot={snapshot} options={options} selected={selected} onSelect={setPreviewId}/>
    </div>
    <section className="dispatch-board-routes" aria-labelledby="dispatch-board-routes-title">
      <header className="dispatch-board-routes-head">
        <h2 id="dispatch-board-routes-title">Рейсы для поставки</h2>
        {risk && <p>Срок приёмки <time dateTime={risk.deadline}>{stamp(risk.deadline)}</time></p>}
      </header>
      {risk ? <div className="dispatch-board-table-wrap">
        <table className="dispatch-board-table">
          <thead><tr><th scope="col">Рейс</th><th scope="col">Оценка рейса</th><th scope="col">К сроку</th><th scope="col">Расчётная приёмка, UTC</th><th scope="col">Стоимость</th></tr></thead>
          <tbody>{options.map(option => {
            const active = selected?.id === option.id;
            const forecast = estimate(risk, option, totalKg, lotAcceptedKg);
            const label = tripLabel(option);
            return <tr key={option.id} className={active ? "dispatch-route-selected" : undefined} onClick={() => setPreviewId(option.id)}>
              <td><button className="dispatch-route-button" type="button" aria-pressed={active} aria-label={`Показать прогноз для рейса: ${label}`} onClick={() => setPreviewId(option.id)}><i aria-hidden="true"/>{label}</button>
                {applied?.id === option.id && <span className="dispatch-route-in-plan">В плане</span>}</td>
              <td><RouteStatus option={option} margin={dispatchDepthMargin(snapshot, option)}/></td>
              <td><strong>{tonnes(forecast.projectedKg)}</strong>{forecast.projectedKg !== null && totalKg !== null && <small> / {tonnes(totalKg)}</small>}</td>
              <td>{forecast.arrival ? <time dateTime={forecast.arrival}>{timeLabel(forecast.arrival)}</time> : "—"}</td>
              <td>{forecast.costRub === null ? "—" : rub(forecast.costRub)}</td>
            </tr>;
          })}</tbody>
        </table>
      </div> : <p className="dispatch-board-routes-empty">Для выбранной поставки расчёт рейсов недоступен.</p>}
      {hasReservePlans && <div className="dispatch-board-reserve"><Icon name="route" size={15}/><button type="button" className="dispatch-tools-link" onClick={onShowReserve}>Открыть резервный план<Icon name="right" size={14}/></button></div>}
    </section>
    <footer className="dispatch-board-footer">
      <p>{fromNotice22 ? "Глубина — по РЕЧ-22. " : ""}Партия, флот и тарифы — учебные.</p>
      <div className="dispatch-board-controls">{controls}<button className="dispatch-board-source-link" type="button" aria-haspopup="dialog" aria-controls={sourceId} onClick={() => sourceDialog.current?.showModal()}><Icon name="layers" size={14}/>Источники и допущения</button></div>
    </footer>
    <dialog ref={sourceDialog} id={sourceId} className="dispatch-board-sources" aria-labelledby={sourceTitle}>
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
