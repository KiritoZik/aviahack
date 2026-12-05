import type { Option, Snapshot, Strategy } from "./contracts";
import { Icon, type IconName } from "./icons";
import { modeLabel, nodeLabel, number, optionStatus, rub, stamp, strategyLabel, tonnes } from "./presentation";

const strategyIcon: Record<Strategy["strategy"], IconName> = { deliverability: "target", cost: "coin", time: "clock" };

export function PathDetail({ option, points = {} }: { option: Option; points?: Record<string, string> }) {
  return <details className="detail path-detail">
    <summary><span>{option.label}</span><span className={`badge ${option.status === "feasible" ? "green" : option.status === "conditional" ? "amber" : "neutral"}`}>{optionStatus[option.status]}</span></summary>
    <div className="path-content">
      {option.reasons.length > 0 && <ul className="compact-list">{option.reasons.map((reason, index) => <li key={index}>{reason}</li>)}</ul>}
      {option.status !== "excluded" && <p className="muted">Масса {tonnes(option.kg)} · объём {number.format(option.volume_m3)} м³ · стоимость рейса {rub(option.cost_rub)} · остаток этой заявки {tonnes(option.remaining_request_kg)}</p>}
      {option.actions.length > 0 && <ol className="path-steps">{option.actions.map((action, index) => <li key={`${action.segment}-${index}`}>
        <strong>{action.operation === "transfer" ? `Перевалка · ${nodeLabel(action.origin, points)}` : `${nodeLabel(action.origin, points)} → ${nodeLabel(action.destination, points)}`}</strong>
        <span>{modeLabel[action.mode]} · {stamp(action.start)} — {stamp(action.end)}</span>
        {action.resources.length > 0 && <span>Ресурсы · {action.resources.join(", ")}</span>}
      </li>)}</ol>}
    </div>
  </details>;
}

export function Recommendations({ snapshot, selectedPath, onPreview }: { snapshot: Snapshot; selectedPath?: string; onPreview: (id: string) => void }) {
  const { risk } = snapshot;
  const strategies = risk?.strategies ?? [];
  const repeated = strategies.length > 1 && new Set(strategies.map(strategy => strategy.path_id)).size < strategies.length;
  return <section className="panel recommendations-panel" id="recommendations" aria-labelledby="recommendations-title">
    <div className="panel-header">
      <div className="panel-title"><span className="heading-icon blue"><Icon name="route"/></span><div><h2 id="recommendations-title" tabIndex={-1}>Рекомендации по маршруту</h2><p>{risk ? `Поставка ${risk.shipment_id} · дедлайн ${stamp(risk.deadline)}` : "Расчёт для выбранного среза"}</p></div></div>
      {strategies.length > 0 && <span className="badge blue">Расчётные варианты</span>}
    </div>
    <div className="panel-body">
      {!risk ? <p className="muted">Для этой точки и груза расчёт маршрутов отсутствует.</p> : <>
        <div className="comparison-base"><div><strong>Без корректировки</strong><span>Исходный рейс с учётом уже принятого</span></div><div><span>Примут к сроку</span><strong>{tonnes(risk.expected_kg)}</strong></div><div><span>Останется к сроку</span><strong>{tonnes(risk.shortfall_kg)}</strong></div><div><span>Расходы на рейс</span><strong>{risk.baseline.status === "feasible" ? rub(risk.baseline.cost_rub) : "—"}</strong></div></div>
        {strategies.length > 0 ? <>
          <div className="strategy-grid">{strategies.map(strategy => {
            const option = risk.options.find(item => item.id === strategy.path_id);
            return <article className="strategy-card" key={strategy.strategy}>
              <div className="strategy-title"><span className="heading-icon blue"><Icon name={strategyIcon[strategy.strategy]} size={18}/></span><h3>{strategyLabel[strategy.strategy]}</h3></div>
              <p>{option?.label ?? strategy.path_id}</p>
              <dl className="short-data">
                <div><dt>Примут к сроку</dt><dd>{tonnes(strategy.deadline_kg)}</dd></div>
                <div><dt>Останется к сроку</dt><dd>{tonnes(strategy.remaining_kg)}</dd></div>
                <div><dt>Расходы на рейсы</dt><dd>{rub(strategy.total_cost_rub)}</dd></div>
                <div><dt>Приёмка</dt><dd>{stamp(strategy.final_at)}</dd></div>
              </dl>
              <div className="strategy-actions">
                <button type="button" className={`small-button ${selectedPath === strategy.path_id ? "is-active" : ""}`} aria-pressed={selectedPath === strategy.path_id} onClick={() => { onPreview(strategy.path_id); document.getElementById("route-map")?.scrollIntoView(); }}><Icon name="map" size={16}/> На схеме</button>
              </div>
            </article>;
          })}</div>
          <p className="muted comparison-note">Сравнение при одинаковой массе к дедлайну. {repeated && "Некоторые цели дают один и тот же маршрут."}</p>
        </> : <p className="muted">Сопоставимых вариантов в этом срезе нет. Доступные рейсы и причины отказов приведены ниже.</p>}
        <h3 className="subheading">Рейсы и ограничения</h3>
        {[risk.baseline, ...risk.options].map(option => <PathDetail key={option.id} option={option} points={snapshot.points}/>)}
      </>}
    </div>
  </section>;
}
