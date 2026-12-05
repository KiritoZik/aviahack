import { useState, type ReactNode } from "react";
import type { Evidence, ForecastDay, PassageDepthEstimate } from "./contracts";
import { Icon } from "./icons";
import { date, number, shortDate, stamp } from "./presentation";

function sourceUrl(source: string) {
  const match = /(?:^| · )(https?:\/\/[^\s]+)$/i.exec(source.trim());
  if (!match) return null;
  try {
    const url = new URL(match[1]);
    return !url.username && !url.password ? url : null;
  } catch {
    return null;
  }
}

export function SourceLink({ source, label = "Открыть источник" }: { source: string; label?: string }) {
  const url = sourceUrl(source);
  const title = source.split(" · ").slice(0, -1).join(" · ");
  return url
    ? <a href={url.href} className="source-link" target="_blank" rel="noreferrer">{title || label} <Icon name="external" size={14}/></a>
    : <span className="muted">{source}</span>;
}

function originLabel(item: Evidence) {
  if (item.measure === "dispatcher_sounding_depth") return "Допущение сценария";
  if (item.kind === "forecast") return item.daily?.length ? "Расчёт системы" : "Внешний прогноз";
  return "Наблюдение источника";
}

export function EvidenceDetails({ item }: { item: Evidence }) {
  return <article className="evidence-item">
    <div><span className={`badge ${item.kind === "forecast" ? "blue" : "neutral"}`}>{originLabel(item)}</span><h3>{item.measure === "dispatcher_sounding_depth" ? "Глубина по промеру диспетчера" : item.measure}</h3></div>
    <p>{item.measure === "dispatcher_sounding_depth" ? `${number.format(Number(item.value))} см`
      : `${item.value}${item.unit !== "категория" ? ` · ${item.unit}` : ""}`}</p>
    {item.quality && <p className="muted">{item.quality}</p>}
    <dl className="evidence-meta">
      <div><dt>Участок</dt><dd>{item.segment}</dd></div>
      {item.observed_at && <div><dt>Измерено</dt><dd><time dateTime={item.observed_at}>{stamp(item.observed_at)}</time></dd></div>}
      <div><dt>{item.measure === "dispatcher_sounding_depth" ? "Период действия" : "Период"}</dt><dd><time dateTime={item.period.start}>{stamp(item.period.start)}</time> — <time dateTime={item.period.end}>{stamp(item.period.end)}</time></dd></div>
      <div><dt>Выпуск</dt><dd><time dateTime={item.issued_at}>{stamp(item.issued_at)}</time></dd></div>
      <div><dt>Доступно с</dt><dd><time dateTime={item.known_at}>{stamp(item.known_at)}</time></dd></div>
    </dl>
    <SourceLink source={item.source_ref}/>
  </article>;
}

export function DispatcherSounding({ items }: { items: Evidence[] }) {
  const soundings = items.filter(item => item.kind === "observation" && item.measure === "dispatcher_sounding_depth")
    .sort((a, b) => Date.parse(b.known_at) - Date.parse(a.known_at));
  return <>{soundings.map((sounding, index) => <details className="panel lot-execution"
    key={`${sounding.segment}/${sounding.known_at}/${index}`}>
    <summary>Учебный промер диспетчера · <strong>{number.format(Number(sounding.value))} см</strong> · доступен с <time dateTime={sounding.known_at}>{stamp(sounding.known_at)}</time></summary>
    <EvidenceDetails item={sounding}/>
  </details>)}</>;
}

export function RiskEvidence({ items, sources }: { items: Evidence[]; sources: string[] }) {
  if (!sources.length) return null;
  return <div className="risk-evidence">
    <h3>Публикации из источников расчёта</h3>
    {sources.map(source => {
      const reports = items.filter(item => item.source_ref === source);
      return <div className="risk-evidence-source" key={source}>
        {reports.map(item => <article className="risk-evidence-item" key={`${item.measure}-${item.segment}-${item.issued_at}`}>
          <span className={`badge ${item.kind === "forecast" ? "blue" : "neutral"}`}>{originLabel(item)}</span>
          <strong>{item.measure}</strong>
          <p>Выпуск <time dateTime={item.issued_at}>{stamp(item.issued_at)}</time> · доступно с <time dateTime={item.known_at}>{stamp(item.known_at)}</time></p>
        </article>)}
        <SourceLink source={source}/>
      </div>;
    })}
  </div>;
}

const shortDay = (day: string) => day.slice(5).split("-").reverse().join(".");
const signed = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1, signDisplay: "exceptZero" });

function yScale(values: number[]) {
  const low = Math.min(...values);
  const high = Math.max(...values);
  const roughStep = Math.max((high - low) / 4, 1);
  const magnitude = 10 ** Math.floor(Math.log10(roughStep));
  const step = ([1, 2, 2.5, 5, 10].find(factor => factor * magnitude >= roughStep) ?? 10) * magnitude;
  const min = (Math.floor(low / step) - 1) * step;
  const max = (Math.ceil(high / step) + 1) * step;
  const ticks = Array.from({ length: Math.round((max - min) / step) + 1 }, (_, index) => min + index * step);
  return { ticks, top: (value: number) => 100 * (max - value) / (max - min) };
}

function ForecastChart({ days, item }: { days: ForecastDay[]; item: Evidence }) {
  const [picked, setPicked] = useState(days[0].day);
  const selected = days.find(day => day.day === picked) ?? days[0];
  const hasCautious = days.some(day => day.cautious_cm !== null);
  const showsCautious = hasCautious || /глубин/i.test(item.measure);
  const hasChanges = days.some(day => day.change_from_observation_cm !== undefined);
  const values = days.flatMap(day => day.cautious_cm === null ? [day.estimate_cm] : [day.estimate_cm, day.cautious_cm]);
  const { ticks, top } = yScale(values);
  const left = (index: number) => 100 * (index + 0.5) / days.length;
  const estimateLine = days.map((day, index) => `${left(index)},${top(day.estimate_cm)}`).join(" ");
  const cautiousLine = days.map((day, index) => day.cautious_cm === null ? "" :
    `${index > 0 && days[index - 1].cautious_cm !== null ? "L" : "M"} ${left(index)},${top(day.cautious_cm)}`).join(" ");
  const display = (value: number) => `${number.format(value)} ${item.unit}`;
  return <>
    <div className="forecast-grid">
      <div className="forecast-visual">
        <p className="forecast-axis-title">{item.measure}, {item.unit}</p>
        <div className="forecast-chart" role="group" aria-label={`${item.measure}. Выберите дату для дневной оценки.`}>
          <div className="forecast-axis" aria-hidden="true">{ticks.map(tick => <span key={tick} style={{ top: `${top(tick)}%` }}>{number.format(tick)}</span>)}</div>
          <div className="forecast-plot">
            {ticks.map(tick => <i className="forecast-gridline" aria-hidden="true" key={tick} style={{ top: `${top(tick)}%` }}/>) }
            <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
              <polyline points={estimateLine} className="forecast-estimate" vectorEffect="non-scaling-stroke"/>
              {hasCautious && <path d={cautiousLine} className="forecast-cautious" vectorEffect="non-scaling-stroke"/>}
            </svg>
            {days.map(day => <button key={day.day} type="button" className="forecast-day" aria-pressed={day === selected}
              aria-label={`${date(day.day)}, точечная оценка ${display(day.estimate_cm)}${day.cautious_cm === null ? "" : `, осторожная ${display(day.cautious_cm)}`}`}
              onClick={() => setPicked(day.day)}>
              <span className="forecast-dot" style={{ top: `${top(day.estimate_cm)}%` }}/>
              {day.cautious_cm !== null && <span className="forecast-dot cautious" style={{ top: `${top(day.cautious_cm)}%` }}/>}
              <time dateTime={day.day}>{shortDay(day.day)}</time>
            </button>)}
          </div>
        </div>
        <div className="forecast-legend"><span><i/>Точечная оценка</span>{hasCautious && <span><i className="cautious"/>Осторожный сценарий</span>}</div>
      </div>
      <aside className="forecast-readout" aria-live="polite" aria-atomic="true">
        <span className="forecast-readout-label">На <time dateTime={selected.day}>{date(selected.day)}</time></span>
        <p className="forecast-value">{display(selected.estimate_cm)}</p>
        <p className="muted">Расчёт системы · точечная оценка</p>
        {showsCautious && <div className="forecast-readout-row"><span>Осторожный сценарий</span><strong>{selected.cautious_cm === null ? "Нет оценки" : display(selected.cautious_cm)}</strong></div>}
        {selected.change_from_observation_cm !== undefined && <div className="forecast-readout-row"><span>К последнему уровню</span><strong>{signed.format(selected.change_from_observation_cm)} {item.unit}</strong></div>}
        {selected.historical_mae_cm !== null && <details className="detail forecast-calibration"><summary>Точность по архиву</summary>
          <dl><div><dt>Средняя абсолютная ошибка</dt><dd>{display(selected.historical_mae_cm)}</dd></div>
          {selected.persistence_mae_cm !== null && <div><dt>Ошибка инерционного прогноза</dt><dd>{display(selected.persistence_mae_cm)}</dd></div>}
          <div><dt>Проверено прогнозов</dt><dd>{number.format(selected.n)}</dd></div></dl>
        </details>}
      </aside>
    </div>
    <details className="detail chart-details"><summary>Дневные значения</summary>
      <div className="table-wrap"><table><thead><tr><th scope="col">Дата</th><th scope="col">Точечная оценка, {item.unit}</th>{hasCautious && <th scope="col">Осторожная оценка, {item.unit}</th>}
        {hasChanges && <><th scope="col">К последнему уровню, {item.unit}</th><th scope="col">MAE модели, {item.unit}</th><th scope="col">MAE инерции, {item.unit}</th><th scope="col">Пар в архиве</th></>}
      </tr></thead><tbody>{days.map(day => <tr key={day.day}>
        <th scope="row"><time dateTime={day.day}>{shortDay(day.day)}</time></th><td>{number.format(day.estimate_cm)}</td>
        {hasCautious && <td>{day.cautious_cm === null ? "Нет оценки" : number.format(day.cautious_cm)}</td>}
        {hasChanges && <><td>{day.change_from_observation_cm === undefined ? "—" : signed.format(day.change_from_observation_cm)}</td>
          <td>{day.historical_mae_cm === null ? "—" : number.format(day.historical_mae_cm)}</td>
          <td>{day.persistence_mae_cm === null ? "—" : number.format(day.persistence_mae_cm)}</td><td>{day.n}</td></>}
      </tr>)}</tbody></table></div>
    </details>
  </>;
}

const percentage = new Intl.NumberFormat("ru-RU", { style: "percent", maximumFractionDigits: 1 });

function DepthWindows({ windows }: { windows: PassageDepthEstimate[] }) {
  return <section className="hydro-review" aria-labelledby="depth-windows-title">
    <div className="analysis-section-heading"><div>
      <h3 id="depth-windows-title">Оценка достаточной глубины</h3>
      <p>Доля архивных сценариев ошибок, в которых глубина достигает осадки с запасом на всех местных датах перехода.</p>
    </div></div>
    <div className="table-wrap" role="region" aria-labelledby="depth-windows-title" tabIndex={0}>
      <table><thead><tr><th scope="col">Рейс</th><th scope="col">Местные сутки</th><th scope="col">Порог, см</th><th scope="col">Эмпирическая доля</th></tr></thead>
        <tbody>{windows.map(window => <tr key={`${window.path_id}/${window.segment}/${window.start}`}>
          <th scope="row">{window.path_label}<br/><small>{window.segment}</small></th>
          <td><time dateTime={window.first_date}>{shortDate(window.first_date)}</time>{window.first_date !== window.last_date && <> — <time dateTime={window.last_date}>{shortDate(window.last_date)}</time></>}</td>
          <td>{window.required_depth_cm === null ? "Нет данных" : number.format(window.required_depth_cm)}</td>
          <td>{window.probability === null ? "Нет оценки" : percentage.format(window.probability)}<br/>
            <small>{window.matching_cases !== null ? `${window.matching_cases} из ${window.calibration_cases}` : `Доступно случаев: ${window.calibration_cases}`}</small></td>
        </tr>)}</tbody>
      </table>
    </div>
    <p className="muted">Для перехода на несколько дней берутся ошибки одного прошлого выпуска. Оценка требует от восьми полных выпусков и относится только к глубине на участке.</p>
  </section>;
}

export function Forecast({ items, depthWindows = [], notice, onShowRisk }: { items: Evidence[]; depthWindows?: PassageDepthEstimate[]; notice?: ReactNode; onShowRisk?: () => void }) {
  const [chosen, setChosen] = useState<string>();
  const numeric = new Map<string, { item: Evidence; days: ForecastDay[] }>();
  const sorted = items.filter(item => item.kind === "forecast").sort((a, b) => Date.parse(b.issued_at) - Date.parse(a.issued_at));
  for (const item of sorted) {
    const key = `${item.measure}/${item.segment}`;
    if (item.daily?.length && !numeric.has(key)) {
      numeric.set(key, { item, days: [...item.daily].sort((a, b) => a.day.localeCompare(b.day)) });
    }
  }
  const keys = [...numeric.keys()];
  const defaultMeasure = keys.find(key => /глубин/i.test(key)) ?? keys[0];
  const selected = chosen && numeric.has(chosen) ? chosen : defaultMeasure;
  const series = numeric.get(selected);
  const sources = series ? [series.item, ...items.filter(item => item !== series.item)] : items;
  const duplicate = (measure: string) => [...numeric.values()].filter(entry => entry.item.measure === measure).length > 1;
  return <section className="panel forecast-panel" id="forecast" aria-labelledby="forecast-title">
    <div className="panel-header">
      <div className="panel-title"><span className="heading-icon blue"><Icon name="chart"/></span><div><h2 id="forecast-title" tabIndex={-1}>Прогноз по участку</h2>{series && <p>{series.item.segment.replace(/\s*\(№[^)]*\)$/, "")}</p>}</div></div>
      {onShowRisk && <button className="small-button forecast-risk-link" type="button" onClick={onShowRisk}>К риску поставки <Icon name="arrow" size={16}/></button>}
    </div>
    <div className="panel-body">
      {notice}
      {series ? <>
        {keys.length > 1 && <div className="forecast-toolbar">
          <div className="segmented forecast-switch" role="group" aria-label="Величина прогноза">{keys.map(key => {
            const item = numeric.get(key)!.item;
            const label = /глубин/i.test(item.measure) ? "Глубина" : /уров/i.test(item.measure) ? "Уровень воды" : item.measure;
            return <button key={key} type="button" aria-pressed={selected === key} onClick={() => setChosen(key)}>{label}{duplicate(item.measure) && ` · ${item.segment}`}</button>;
          })}</div>
        </div>}
        <ForecastChart key={`${selected}/${series.item.issued_at}`} days={series.days} item={series.item}/>
        <details className="detail"><summary>Как получен прогноз</summary>
          <p>Адаптивный статистический прогноз использует последнее значение и трёхсуточный тренд уровня. Поправка равна горизонту в сутках, умноженному на суточный тренд и вес. Вес выбирается по ошибкам доступных прошлых выпусков. При недостатке данных или преимуществе инерции берётся последнее значение.</p>
          {/глубин/i.test(series.item.measure) && <p>Осторожная оценка вычитает эмпирическую поправку за прежние завышения глубины. Для движения берётся нижняя оценка на всём интервале и отдельно проверяются осадка и запас.</p>}
        </details>
      </> : <p className="analytics-empty">Числовой прогноз для этого среза отсутствует.</p>}
      {depthWindows.length > 0 && <DepthWindows windows={depthWindows}/>}
      {sources.length > 0 && <details className="detail" open={!series}><summary>{series ? "Источники и методика" : "Публикации и наблюдения"} <span className="count">{sources.length}</span></summary>{sources.map((item, index) => <EvidenceDetails key={`${item.source_ref}-${item.measure}-${index}`} item={item}/>)}</details>}
    </div>
  </section>;
}
