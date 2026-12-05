import { useId, useState } from "react";
import type { Evidence } from "./contracts";
import { Icon } from "./icons";
import { evidenceLabel, number, stamp } from "./presentation";

type ForecastDay = { date: string; estimate: number; conservative: number | null };

export function EvidenceDetails({ item }: { item: Evidence }) {
  const webLink = /^https?:\/\//i.test(item.source_ref);
  return <article className="evidence-item">
    <div><span className="badge blue">{evidenceLabel[item.kind]}</span><h3>{item.measure}</h3></div>
    <p>{item.value}{item.unit !== "категория" ? ` · ${item.unit}` : ""}</p>
    {item.quality && <p className="muted">{item.quality}</p>}
    <dl className="evidence-meta">
      <div><dt>Участок</dt><dd>{item.segment}</dd></div>
      <div><dt>Период</dt><dd>{stamp(item.period.start)} — {stamp(item.period.end)}</dd></div>
      <div><dt>Выпуск</dt><dd>{stamp(item.issued_at)}</dd></div>
      <div><dt>Доступно с</dt><dd>{stamp(item.known_at)}</dd></div>
    </dl>
    {webLink ? <a href={item.source_ref} className="source-link" target="_blank" rel="noreferrer">Источник <Icon name="external" size={14}/></a> : <span className="muted">Источник · {item.source_ref}</span>}
  </article>;
}

function ForecastChart({ days, unit, measure }: { days: ForecastDay[]; unit: string; measure: string }) {
  const fill = useId();
  const values = days.flatMap(day => day.conservative === null ? [day.estimate] : [day.estimate, day.conservative]);
  const rawMin = Math.min(...values);
  const rawMax = Math.max(...values);
  const unitStep = Math.pow(10, Math.floor(Math.log10(Math.max(1, rawMax - rawMin) / 3)));
  const step = Math.max(1, Math.ceil((rawMax - rawMin) / 3 / unitStep) * unitStep);
  const min = Math.floor(rawMin / step) * step - step;
  const max = Math.max(min + step * 3, Math.ceil(rawMax / step) * step + step);
  const ticks = Array.from({ length: Math.round((max - min) / step) + 1 }, (_, index) => min + index * step);
  const x = (index: number) => 57 + 551 * (days.length > 1 ? index / (days.length - 1) : .5);
  const y = (value: number) => 146 - 121 * (value - min) / (max - min);
  const points = days.map((day, index) => `${x(index)},${y(day.estimate)}`);
  const conservative = days.map((day, index) => day.conservative === null ? null : `${x(index)},${y(day.conservative)}`);
  const completeStress = conservative.every(Boolean);
  return <>
    <div className="chart-plot"><svg viewBox="0 0 640 181" role="img" aria-label={`${measure}, ${unit}. Дневные значения доступны в таблице.`}>
      <defs><linearGradient id={fill} x1="0%" x2="0%" y1="0%" y2="100%" gradientUnits="objectBoundingBox"><stop offset="0" stopColor="#c8d9ff" stopOpacity=".72"/><stop offset="1" stopColor="#e9f0ff" stopOpacity=".2"/></linearGradient></defs>
      <text x="19" y="16" className="chart-label">{unit}</text>
      {ticks.map(tick => <g key={tick}><line x1="56" x2="609" y1={y(tick)} y2={y(tick)} className="chart-rule"/><text x="45" y={y(tick) + 4} textAnchor="end" className="chart-label">{number.format(tick)}</text></g>)}
      <polygon points={`${x(0)},146 ${points.join(" ")} ${x(days.length - 1)},146`} fill={`url(#${fill})`}/>
      {completeStress && <polyline points={conservative.join(" ")} className="chart-stress"/>}
      <polyline points={points.join(" ")} className="chart-series"/>
      {days.map((day, index) => <g key={`${day.date}-${index}`}>
        <circle cx={x(index)} cy={y(day.estimate)} r="4" className="chart-point"><title>{day.date} · {day.estimate} {unit}</title></circle>
        {day.conservative !== null && <circle cx={x(index)} cy={y(day.conservative)} r="3" className="stress-point"><title>{day.date} · осторожная оценка {day.conservative} {unit}</title></circle>}
        <text x={x(index)} y="168" textAnchor="middle" className="chart-label chart-day">{day.date}</text>
      </g>)}
    </svg></div>
    <div className="chart-legend"><span><i className="line-key"/>Точечная оценка</span>{conservative.some(Boolean) && <span><i className="line-key orange"/>Осторожный сценарий</span>}</div>
    <details className="detail chart-details"><summary>Дневные значения</summary>
      <div className="table-wrap"><table><thead><tr><th>Дата</th><th>Оценка, {unit}</th>{conservative.some(Boolean) && <th>Осторожная оценка, {unit}</th>}</tr></thead>
      <tbody>{days.map((day, index) => <tr key={`${day.date}-${index}`}><th scope="row">{day.date}</th><td>{number.format(day.estimate)}</td>{conservative.some(Boolean) && <td>{day.conservative === null ? "—" : number.format(day.conservative)}</td>}</tr>)}</tbody></table></div>
    </details>
  </>;
}

export function Forecast({ items }: { items: Evidence[] }) {
  const [chosen, setChosen] = useState<string>();
  const numeric = new Map<string, { item: Evidence; days: ForecastDay[] }>();
  const sorted = items.filter(item => item.kind === "forecast").sort((a, b) => Date.parse(b.issued_at) - Date.parse(a.issued_at));
  for (const item of sorted) {
    const days = item.daily?.map(day => ({ date: day.day.slice(5).split("-").reverse().join("."), estimate: day.estimate_cm, conservative: day.cautious_cm })) ?? [];
    if (days.length && !numeric.has(item.measure)) numeric.set(item.measure, { item, days });
  }
  const labels = [...numeric.keys()];
  const defaultMeasure = labels.find(label => /глубин/i.test(label)) ?? labels[0];
  const selected = chosen && numeric.has(chosen) ? chosen : defaultMeasure;
  const series = numeric.get(selected);
  const calibration = series?.item.daily?.[2];
  return <section className="panel forecast-panel" id="forecast" aria-labelledby="forecast-title">
    <div className="panel-header">
      <div className="panel-title"><span className="heading-icon blue"><Icon name="chart"/></span><div><h2 id="forecast-title" tabIndex={-1}>Прогноз по участку</h2><p>{series ? `${series.days.length} дней · выпуск ${stamp(series.item.issued_at)}` : "Выпуски, доступные к срезу"}</p></div></div>
      {series && <span className="badge blue">Модельный</span>}
    </div>
    <div className="panel-body">
      {series ? <>
        <div className="segmented" aria-label="Величина прогноза">{labels.map(label => <button key={label} type="button" aria-pressed={selected === label} onClick={() => setChosen(label)}>{/глубин/i.test(label) ? "Глубина" : /уров/i.test(label) ? "Уровень воды" : label}</button>)}</div>
        <ForecastChart days={series.days} unit={series.item.unit} measure={series.item.measure}/>
        <p className="forecast-note"><Icon name="info" size={17}/>{series.item.quality || "Сценарные оценки по выбранному участку."}</p>
        {calibration && calibration.historical_mae_cm !== null && <p className="forecast-note">Средняя абсолютная ошибка на 3-и сутки: {number.format(calibration.historical_mae_cm)} см{calibration.persistence_mae_cm !== null && `, инерционный прогноз ${number.format(calibration.persistence_mae_cm)} см`} · {calibration.n} выпусков в проверке.</p>}
      </> : <p className="muted">Числовой ряд прогноза для этого среза отсутствует.{items.length > 0 && " Доступные публикации приведены ниже."}</p>}
      {items.length > 0 && <details className="detail"><summary>Источники и доступность <span className="count">{items.length}</span></summary>{items.map((item, index) => <EvidenceDetails key={`${item.source_ref}-${item.measure}-${index}`} item={item}/>)}</details>}
    </div>
  </section>;
}
