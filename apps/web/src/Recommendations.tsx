import type { Option, Snapshot, Strategy } from "./contracts";
import { Contingency } from "./Contingency";
import { AllocationComparison } from "./AllocationComparison";
import { Icon, type IconName } from "./icons";
import { modeLabel, nodeLabel, number, optionStatus, rub, stamp, strategyLabel, tonnes } from "./presentation";

const strategyIcon: Record<Strategy["strategy"], IconName> = { deliverability: "target", cost: "coin", time: "clock" };

export function PathDetail({ option, points = {} }: { option: Option; points?: Record<string, string> }) {
  return <details className="detail path-detail">
    <summary><span>{option.label}</span><span className={`badge ${option.status === "feasible" ? "green" : option.status === "conditional" ? "amber" : "neutral"}`}>{optionStatus[option.status]}</span></summary>
    <div className="path-content">
      {option.reasons.length > 0 && <ul className="compact-list">{option.reasons.map((reason, index) => <li key={index}>{reason}</li>)}</ul>}
      {option.status !== "excluded" && <dl className="path-capacity">
        <div><dt>Масса рейса</dt><dd>{tonnes(option.kg)}</dd></div>
        <div><dt>Объём груза</dt><dd>{number.format(option.volume_m3)} м³</dd></div>
        <div><dt>Стоимость рейса</dt><dd>{rub(option.cost_rub)}</dd></div>
        <div><dt>Остаток заявки</dt><dd>{tonnes(option.remaining_request_kg)}</dd></div>
      </dl>}
      {option.actions.length > 0 && <ol className="path-steps">{option.actions.map((action, index) => <li key={`${action.segment}-${index}`}>
        <strong>{action.operation === "transfer" ? `Перевалка · ${nodeLabel(action.origin, points)}` : `${nodeLabel(action.origin, points)} → ${nodeLabel(action.destination, points)}`}</strong>
        <span>{modeLabel[action.mode]} · {stamp(action.start)} — {stamp(action.end)}</span>
        {action.resources.length > 0 && <span>Ресурсы · {action.resources.join(", ")}</span>}
      </li>)}</ol>}
    </div>
  </details>;
}

function DeliveryBar({ target, accepted, expected }: { target: number | null; accepted: number; expected: number | null }) {
  if (target === null || expected === null || target <= 0) return null;
  const forecast = Math.max(0, expected - accepted);
  const shortfall = Math.max(0, target - expected);
  return <div className="delivery-bar" role="img" aria-label={`Факт ${tonnes(accepted)}, ожидается ещё ${tonnes(forecast)}, недопоставка к сроку ${tonnes(shortfall)}`}>
    {[{ name: "actual", kg: accepted }, { name: "expected", kg: forecast }, { name: "shortfall", kg: shortfall }]
      .filter(segment => segment.kg > 0).map(segment => <span key={segment.name} className={segment.name} style={{ flexGrow: segment.kg }}/>)}
  </div>;
}

export function Recommendations({ snapshot, selectedPath, onPreview }: { snapshot: Snapshot; selectedPath?: string; onPreview: (id: string) => void }) {
  const { risk } = snapshot;
  const strategies = new Map<string, Strategy[]>();
  for (const strategy of risk?.strategies ?? []) {
    const group = strategies.get(strategy.path_id);
    if (group) group.push(strategy);
    else strategies.set(strategy.path_id, [strategy]);
  }
  const target = risk?.expected_kg != null && risk.shortfall_kg !== null ? risk.expected_kg + risk.shortfall_kg : null;
  const accepted = risk ? snapshot.receipts.filter(receipt => receipt.kind === "final" && receipt.node === snapshot.point &&
    receipt.lot === risk.lot && Date.parse(receipt.occurred_at) <= Date.parse(risk.deadline)).reduce((sum, receipt) => sum + receipt.kg, 0) : 0;
  const baselineCost = risk && risk.baseline.status !== "conditional" ? rub(risk.baseline.cost_rub) : "Неизвестны";
  const baselineArrival = risk?.baseline.status === "feasible" && risk.baseline.kg > 0 ? risk.baseline.acceptance_at : null;
  return <section className="panel recommendations-panel" id="recommendations" aria-labelledby="recommendations-title">
    <div className="panel-header">
      <div className="panel-title"><span className="heading-icon blue"><Icon name="route"/></span><div>
        <h2 id="recommendations-title" tabIndex={-1}>Варианты доставки</h2>
        {risk && <>
          <p>{snapshot.cargos[snapshot.cargo]} · {snapshot.points[snapshot.point]}</p>
          <p>Учебная поставка к <time dateTime={risk.deadline}>{stamp(risk.deadline)}</time></p>
        </>}
      </div></div>
    </div>
    <div className="panel-body">
      <Contingency value={snapshot.contingency}/>
      {snapshot.allocation && <AllocationComparison allocation={snapshot.allocation} cargos={snapshot.cargos}/>}
      {!risk ? <p className="analytics-empty">Нет расчёта для этой точки и груза.</p> : <>
        {target !== null && target > 0 && <div className="comparison-intro">
          <div className="delivery-legend"><span><i className="actual"/>Принято к срезу <strong>{tonnes(accepted)}</strong></span><span><i className="expected"/>Ожидается по модели</span><span><i className="shortfall"/>Недопоставка</span></div>
          <p className="delivery-target">Объём поставки <strong>{tonnes(target)}</strong></p>
        </div>}
        <div className="route-comparison">
          <article className="route-compare-row route-compare-base">
            <div className="route-compare-title"><h3>Без корректировки · модель</h3><p>{risk.baseline.label}</p></div>
            <div className="route-compare-mass"><div><strong>{risk.expected_kg === null ? "Неизвестно" : tonnes(risk.expected_kg)}</strong><span>к сроку</span></div>
              <DeliveryBar target={target} accepted={accepted} expected={risk.expected_kg}/>
              <p>Недопоставка <strong>{risk.shortfall_kg === null ? "неизвестна" : tonnes(risk.shortfall_kg)}</strong></p>
            </div>
            <dl className="route-compare-metrics"><div><dt>Предстоящие расходы</dt><dd>{baselineCost}</dd></div><div><dt>Плановая приёмка</dt><dd>{baselineArrival ? <time dateTime={baselineArrival}>{stamp(baselineArrival)}</time> : "—"}</dd></div></dl>
          </article>
          {[...strategies].map(([pathId, group]) => {
            const strategy = group[0];
            const option = risk.options.find(item => item.id === pathId);
            const shortfall = target === null ? null : Math.max(0, target - strategy.deadline_kg);
            return <article className={`route-compare-row${selectedPath === pathId ? " is-preview" : ""}`} key={pathId}>
              <div className="route-compare-title">
                <h3>{option?.label ?? "Альтернативный маршрут"}</h3>
                <ul className="strategy-goals" aria-label="Цели расчёта">{group.map(entry => <li key={entry.strategy}><Icon name={strategyIcon[entry.strategy]} size={14}/>{strategyLabel[entry.strategy]}</li>)}</ul>
                <button type="button" className={`small-button ${selectedPath === pathId ? "is-active" : ""}`} aria-pressed={selectedPath === pathId} onClick={() => onPreview(pathId)}><Icon name="map" size={16}/> На схеме</button>
              </div>
              <div className="route-compare-mass"><div><strong>{tonnes(strategy.deadline_kg)}</strong><span>к сроку</span></div>
                <DeliveryBar target={target} accepted={accepted} expected={strategy.deadline_kg}/>
                {shortfall !== null && <p>Недопоставка <strong>{tonnes(shortfall)}</strong></p>}
                <p>Остаток к перевозке <strong>{tonnes(strategy.remaining_kg)}</strong></p>
              </div>
              <dl className="route-compare-metrics"><div><dt>Предстоящие расходы</dt><dd>{rub(strategy.total_cost_rub)}</dd></div><div><dt>Плановая приёмка</dt><dd><time dateTime={strategy.final_at}>{stamp(strategy.final_at)}</time></dd></div></dl>
            </article>;
          })}
        </div>
        {strategies.size === 0 && <p className="analytics-empty">{risk.status === "fulfilled" ? "Корректировка не нужна." : risk.status === "conditional" ? "Условия рейсов требуют подтверждения." : "Среди одиночных рейсов на этом срезе допустимых вариантов нет."}</p>}
        <details className="detail comparison-method"><summary>Как сравниваем</summary>
          {strategies.size > 0 && <p>Сравниваем стратегии при одинаковой максимальной массе к сроку.</p>}
          <p>Расходы включают предстоящие исходные и альтернативные рейсы по учебным ставкам.</p>
        </details>
        <h3 className="subheading">Рейсы и ограничения</h3>
        {[risk.baseline, ...risk.options].map(option => <PathDetail key={option.id} option={option} points={snapshot.points}/>) }
      </>}
    </div>
  </section>;
}
