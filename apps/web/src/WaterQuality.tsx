import { useEffect, useState } from "react";
import { SourceLink } from "./Forecast";
import { number, shortDate, tonnes } from "./presentation";
import depthThresholdReport from "./water-depth-threshold.json";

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

function score({ numerator, denominator }: { numerator: number; denominator: number }) {
  return denominator ? `${numerator} из ${denominator}` : "Недостаточно данных (0 из 0)";
}

function DepthThresholdPanel({ series, lowerMethod }: { series: QualitySeries; lowerMethod: string }) {
  const { threshold, horizons } = depthThresholdReport;
  const summary = horizons.find(row => row.lead_days === 3 && row.checked)
    ?? horizons.find(row => row.checked);
  return <section aria-label="Допуск по глубине · Яна, участок № 1399">
    <h3>Допуск по глубине · Яна, участок № 1399</h3>
    <p>{threshold.path_label}, загрузка {tonnes(threshold.load_kg)}. Порог {number.format(threshold.required_cm)} см включает
      осадку {number.format(threshold.draft_cm)} см и запас под килем {number.format(threshold.margin_cm)} см.</p>
    {summary ? <p>Прогноз на {summary.lead_days} сут. по {summary.checked} парам. Ложный допуск у осторожного прогноза
      — <strong>{score(summary.adjusted.false_clearance)}</strong>, у инерции — {score(summary.persistence.false_clearance)}.
      Ложное ограничение — <strong>{score(summary.adjusted.false_restriction)}</strong> и {score(summary.persistence.false_restriction)} соответственно.</p>
      : <p>Недостаточно данных для сравнения по порогу.</p>}
    <p>Каждая проверка относится только к точке промера и конкретной местной дате.</p>
    <details className="detail">
      <summary>Подробности проверки допуска</summary>
      <p>Источник порога — учебный рейс <code>{threshold.path_id}</code> в <code>{threshold.source}</code>.
        Проверяемый участок — {threshold.segment}. Поздние промеры РЕЧ-22 использованы для оценки.</p>
      <SourceLink source={series.source_ref} label="Бюллетень РЕЧ-22"/>
      <p>{lowerMethod} Инерция берёт последний известный промер без поправки.
        Центральный прогноз показан до вычитания поправки. Все методы сопоставлены на одних датах.</p>
      <p>Ложный допуск — прогноз достиг порога, а промер ниже порога. Знаменатель — все прогнозные допуски.
        Ложное ограничение — прогноз ниже порога, а промер достиг порога. Знаменатель — все прогнозные ограничения.</p>
      <div className="table-wrap" role="region" aria-label="Сравнение допуска по глубине на 1, 3 и 5 суток" tabIndex={0}>
        <table>
          <thead><tr>
            <th scope="col">Горизонт, сут.</th>
            <th scope="col">Цели и покрытие</th>
            <th scope="col">Метод</th>
            <th scope="col">Ложный допуск</th>
            <th scope="col">Ложное ограничение</th>
          </tr></thead>
          {horizons.map(row => {
            const methods = [
              { label: "Осторожный прогноз", scores: row.adjusted },
              { label: "Инерция", scores: row.persistence },
              { label: "Центральный прогноз", scores: row.center },
            ];
            return <tbody key={row.lead_days}>{methods.map(({ label, scores }, index) => <tr key={label}>
              {index === 0 && <>
                <th scope="rowgroup" rowSpan={methods.length}>{row.lead_days}</th>
                <td rowSpan={methods.length}>
                  {dates(row.target_start, row.target_end)}<br/>
                  {row.checked} пар · {row.actual_below} промеров ниже порога<br/>
                  <small>Пропуски: {row.missing_pair} без пары, {row.missing_adjustment} без поправки</small><br/>
                  {row.adjustment_min_cm != null && row.adjustment_max_cm != null && <small>
                    Вычтено {number.format(row.adjustment_min_cm)}–{number.format(row.adjustment_max_cm)} см
                  </small>}
                </td>
              </>}
              <th scope="row">{label}</th>
              <td>{score(scores.false_clearance)}</td>
              <td>{score(scores.false_restriction)}</td>
            </tr>)}</tbody>;
          })}
        </table>
      </div>
    </details>
  </section>;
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
    {series.id === "yana-depth" && <DepthThresholdPanel series={series} lowerMethod={report.lower_method}/>}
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
