import { useEffect, useState } from "react";
import { SourceLink } from "./Forecast";
import { number, shortDate } from "./presentation";

interface QualityHorizon {
  lead_days: number;
  target_start: string | null;
  target_end: string | null;
  n: number;
  mae_cm: number | null;
  persistence_mae_cm: number | null;
  overestimates: number;
  overestimates_gt_10_cm: number;
  lower_n: number;
  lower_covered: number;
  lower_start: string | null;
  lower_end: string | null;
}

interface QualitySeries {
  id: string;
  label: string;
  quantity: "level_cm" | "depth_cm";
  source_ref: string;
  availability_basis?: string;
  horizons: QualityHorizon[];
}

interface QualityReport {
  version: string;
  method_version: string;
  method: string;
  lower_method: string;
  series: QualitySeries[];
}

function dates(start: string | null, end: string | null) {
  if (!start || !end) return "—";
  return start === end ? shortDate(start) : `${shortDate(start)} — ${shortDate(end)} ${end.slice(0, 4)}`;
}

function mae(value: number | null) {
  return value == null ? "—" : number.format(value);
}

function QualityTable({ series }: { series: QualitySeries }) {
  const depth = series.quantity === "depth_cm";
  return <div className="table-wrap" role="region" aria-label={`Проверка прогноза. ${series.label}`} tabIndex={0}>
    <table><thead><tr>
      <th scope="col">Горизонт, сут.</th>
      <th scope="col">Даты целей</th>
      <th scope="col">Пар</th>
      <th scope="col">MAE прогноза, см</th>
      <th scope="col">MAE инерции, см</th>
      {depth && <><th scope="col">Завышения<br/><small>из них &gt; 10 см</small></th><th scope="col">Покрытие нижней оценки</th></>}
    </tr></thead>
    <tbody>{series.horizons.map(row => <tr key={row.lead_days}>
      <th scope="row">{row.lead_days}</th>
      <td>{dates(row.target_start, row.target_end)}</td>
      <td>{row.n}</td>
      <td>{mae(row.mae_cm)}</td>
      <td>{mae(row.persistence_mae_cm)}</td>
      {depth && <>
        <td>{row.n ? <>{row.overestimates} из {row.n}<br/><small>{row.overestimates_gt_10_cm} свыше 10 см</small></> : "—"}</td>
        <td>{row.lower_n ? <>{row.lower_covered} из {row.lower_n}<br/><small>{dates(row.lower_start, row.lower_end)}</small></> : "Нет выборки"}</td>
      </>}
    </tr>)}</tbody></table>
  </div>;
}

function QualityPanel({ preferred }: { preferred: string }) {
  const [report, setReport] = useState<QualityReport>();
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [selected, setSelected] = useState(preferred);
  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/v1/water-quality", { cache: "no-store", signal: controller.signal }).then(response => {
      if (!response.ok) throw new Error();
      return response.json();
    }).then(data => {
      if (!controller.signal.aborted) setReport(data);
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, [attempt]);
  const series = report?.series.find(item => item.id === selected) ?? report?.series[0];
  if (failed) return <p role="alert">Проверка качества недоступна. <button className="small-button" type="button" onClick={() => {
    setFailed(false); setAttempt(value => value + 1);
  }}>Повторить</button></p>;
  if (!report) return <p role="status">Загрузка проверки качества…</p>;
  if (!series) return <p role="status">Данных для проверки нет.</p>;
  return <>
    <p>Проверка по наблюдениям РЕЧ-22. MAE — средняя абсолютная ошибка. Инерция использует последнее известное значение на тех же датах.</p>
    <label className="carrier-replan-field">Ряд
      <select value={series.id} onChange={event => setSelected(event.target.value)}>{report.series.map(item =>
        <option value={item.id} key={item.id}>{item.label}</option>)}</select>
    </label>
    <QualityTable series={series}/>
    <details className="detail">
      <summary>Методика и источник</summary>
      <p><strong>{report.method_version}</strong> · {report.method}</p>
      {series.quantity === "depth_cm" && <p>{report.lower_method}</p>}
      {series.availability_basis && <p>{series.availability_basis}</p>}
      <SourceLink source={series.source_ref} label="Бюллетень РЕЧ-22"/>
    </details>
  </>;
}

export function WaterQuality({ preferred }: { preferred: string }) {
  const [open, setOpen] = useState(false);
  return <details className="panel lot-execution" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Качество прогноза воды на 1, 3 и 5 суток</summary>
    {open && <QualityPanel preferred={preferred}/>}
  </details>;
}
