import { useEffect, useState } from "react";
import type { Evidence, Snapshot } from "./contracts";
import { SourceLink } from "./Forecast";
import { date, number, stamp } from "./presentation";

interface ArchiveSource {
  source_ref: string;
  credit: string;
  license: string;
  available_at: string;
}

interface Metric {
  horizon_days: number;
  train_pairs: number;
  test_pairs: number;
  test_seasons: number[];
  ridge_mae_m3s: number;
  persistence_mae_m3s: number;
  ridge_rmse_m3s: number;
  persistence_rmse_m3s: number;
}

interface Research {
  archive_id: string;
  coverage: {
    weather_stations: number;
    stations_with_2026: number;
    issued_weather_runs: number;
    marine_charts: number;
    marine_layers: number;
    labelled_river_ice_seasons: number;
    ice_source_ref: string;
    station_source_ref: string;
  };
  weather: {
    location: string;
    latitude: number;
    longitude: number;
    hours: number;
    first_day: string;
    last_day: string;
    source: ArchiveSource;
    days: Array<{ day: string; hours: number; tavg_c: number | null; precip_mm: number | null; wind_m_s: number | null }>;
  };
  discharge: {
    location: string;
    station_code: string;
    days: number;
    approved_days: number;
    first_day: string;
    last_day: string;
    recent_values: Array<{ day: string; value_m3s: number; flag: "A" | "P" }>;
    source: ArchiveSource;
    train_years: [number, number];
    test_years: [number, number];
    benchmark: Metric[];
  };
  weather_available_at_cutoff: boolean;
  discharge_available_at_cutoff: boolean;
}

interface HydroView {
  segment: string;
  segments: string[];
  weather_reason: string;
  discharge_reason: string;
  ice_reason: string;
  ice_advisories: Array<{ same_segment: boolean; report: Evidence }>;
  research: Research | null;
}

function ArchiveAttribution({ source, available }: { source: ArchiveSource; available: boolean }) {
  return <p className="muted">{source.credit}. {source.license}. {available ? "Издание доступно к дате среза" : "Издание появилось после среза"} · <time dateTime={source.available_at}>{stamp(source.available_at)}</time>. <SourceLink source={source.source_ref}/></p>;
}

const cell = (value: number | null) => value === null ? "Нет данных" : number.format(value);

function ResearchResults({ research }: { research: Research }) {
  const { weather, discharge, coverage } = research;
  return <div className="evidence-item">
    <h3>Ретроспектива по архиву</h3>
    <p>Погодная сетка относится к бару, а ряд расходов — к отдельному гидропосту. Эти данные не участвуют в расчёте текущего рейса.</p>
    <details className="detail" open>
      <summary>Расход воды · {discharge.location}</summary>
      <p>Пост {discharge.station_code} · {number.format(discharge.days)} значений, из них {number.format(discharge.approved_days)} утверждённых · {date(discharge.first_day)} — {date(discharge.last_day)}.</p>
      <p>Обучение {discharge.train_years.join("–")}, тест {discharge.test_years.join("–")}. У обеих моделей одни и те же даты и утверждённые наблюдения. При проверке предполагается суточная задержка публикации.</p>
      <div className="table-wrap"><table>
        <caption>Средняя абсолютная ошибка расхода, м³/с</caption>
        <thead><tr><th scope="col">Горизонт</th><th scope="col">Ridge</th><th scope="col">Инерция</th><th scope="col">Пар / сезонов</th></tr></thead>
        <tbody>{discharge.benchmark.map(metric => <tr key={metric.horizon_days}>
          <th scope="row">{metric.horizon_days} сут.</th><td>{cell(metric.ridge_mae_m3s)}</td><td>{cell(metric.persistence_mae_m3s)}</td><td>{number.format(metric.test_pairs)} / {metric.test_seasons.length}</td>
        </tr>)}</tbody>
      </table></div>
      {discharge.recent_values.length > 0 && <details className="detail">
        <summary>Последние наблюдения на гидропосту</summary>
        <div className="table-wrap"><table>
          <thead><tr><th scope="col">Дата наблюдения</th><th scope="col">Расход, м³/с</th><th scope="col">Статус</th></tr></thead>
          <tbody>{discharge.recent_values.map(reading => <tr key={reading.day}>
            <th scope="row">{date(reading.day)}</th><td>{cell(reading.value_m3s)}</td><td>{reading.flag === "A" ? "Утверждённое" : "Предварительное"}</td>
          </tr>)}</tbody>
        </table></div>
      </details>}
      <ArchiveAttribution source={discharge.source} available={research.discharge_available_at_cutoff}/>
    </details>
    <details className="detail">
      <summary>Погода по реанализу ERA5 · {weather.location}</summary>
      <p>{weather.latitude}° с. ш., {weather.longitude}° в. д. · {number.format(weather.hours)} часов · {date(weather.first_day)} — {date(weather.last_day)}. Показаны до семи завершившихся суток UTC перед срезом.</p>
      {weather.days.length ? <div className="table-wrap"><table>
        <thead><tr><th scope="col">Дата UTC</th><th scope="col">Температура, °C</th><th scope="col">Осадки, мм</th><th scope="col">Ветер, м/с</th><th scope="col">Часов</th></tr></thead>
        <tbody>{weather.days.map(day => <tr key={day.day}>
          <th scope="row">{date(day.day)}</th><td>{cell(day.tavg_c)}</td><td>{cell(day.precip_mm)}</td><td>{cell(day.wind_m_s)}</td><td>{day.hours}</td>
        </tr>)}</tbody>
      </table></div> : <p>В этом окне реанализ отсутствует.</p>}
      <p>В NOAA в 2026 году есть наблюдения с {coverage.stations_with_2026} из {coverage.weather_stations} станций. Архивных выпусков прогноза погоды в комплекте — {coverage.issued_weather_runs}. <SourceLink source={coverage.station_source_ref} label="Набор NOAA"/></p>
      <ArchiveAttribution source={weather.source} available={research.weather_available_at_cutoff}/>
    </details>
    <details className="detail">
      <summary>Покрытие наблюдений за льдом</summary>
      <p>{coverage.marine_charts} морских обзорных карт, {coverage.marine_layers} векторных слоёв. Число размеченных сезонов речного льда на выбранном участке — {coverage.labelled_river_ice_seasons}. <SourceLink source={coverage.ice_source_ref} label="Архив ААНИИ"/></p>
    </details>
    <details className="detail"><summary>Идентификатор архива</summary><code>{research.archive_id}</code></details>
  </div>;
}

function HydroMeteoPanel({ snapshot }: { snapshot: Snapshot }) {
  const [segment, setSegment] = useState("");
  const [retrospective, setRetrospective] = useState(false);
  const [retry, setRetry] = useState(0);
  const [response, setResponse] = useState<{ key: string; data?: HydroView; error?: string }>();
  const params = new URLSearchParams({ as_of: snapshot.as_of });
  if (segment) params.set("segment", segment);
  if (snapshot.revision) params.set("revision", snapshot.revision);
  if (retrospective) params.set("retrospective", "true");
  const url = `/api/v1/scenarios/${encodeURIComponent(snapshot.scenario_id)}/hydrometeo?${params}`;
  const key = `${url}/${retry}`;

  useEffect(() => {
    const controller = new AbortController();
    fetch(url, { signal: controller.signal }).then(async result => {
      if (!result.ok) throw new Error(result.status === 503 && retrospective ? "Архив гидрометеоданных недоступен." : "Не удалось загрузить гидрометеоданные.");
      const data: HydroView = await result.json();
      if (!controller.signal.aborted) setResponse({ key, data });
    }).catch(error => {
      if (!controller.signal.aborted) setResponse({ key, error: error instanceof Error ? error.message : "Не удалось загрузить гидрометеоданные." });
    });
    return () => controller.abort();
  }, [key, retrospective, url]);

  const current = response?.key === key ? response : undefined;
  const view = current?.data;
  const segments = response?.data?.segments ?? [];
  return <section className="panel forecast-panel" aria-labelledby="hydrometeo-title">
    <div className="panel-header">
      <div className="panel-title"><div><h2 id="hydrometeo-title">Погода, расход и лёд</h2>{view && <p>{view.segment}</p>}</div></div>
      <button className="small-button" type="button" aria-pressed={retrospective} onClick={() => setRetrospective(!retrospective)}>{retrospective ? "Закрыть архив" : "Открыть архив"}</button>
    </div>
    <div className="panel-body">
      {segments.length > 1 && <label>Участок <select value={segment || segments[0]} onChange={event => setSegment(event.target.value)}>{segments.map(item => <option key={item}>{item}</option>)}</select></label>}
      {!current && <p role="status">Загрузка гидрометеоданных…</p>}
      {current?.error && <p role="status">{current.error} <button type="button" className="small-button" onClick={() => setRetry(retry + 1)}>Повторить</button></p>}
      {view && <>
        <dl className="hydro-metrics">
          <div><dt>Прогноз погоды</dt><dd>Неизвестен</dd><dd>{view.weather_reason}</dd></div>
          <div><dt>Расход воды, м³/с</dt><dd>Неизвестен</dd><dd>{view.discharge_reason}</dd></div>
          <div><dt>Вероятность речного льда</dt><dd>Не оценена</dd><dd>{view.ice_reason}</dd></div>
        </dl>
        {view.ice_advisories.length > 0 && <details className="detail"><summary>Доступные ледовые бюллетени</summary>
          {view.ice_advisories.map(({ report, same_segment }) => <article className="evidence-item" key={`${report.segment}/${report.issued_at}`}>
            <h3>{report.segment} · {report.value}</h3>
            <p>{same_segment ? "Выбранный участок" : "Контекст бассейна"} · доступно с <time dateTime={report.known_at}>{stamp(report.known_at)}</time></p>
            <SourceLink source={report.source_ref}/>
          </article>)}
        </details>}
        {view.research && <ResearchResults research={view.research}/>}
        {retrospective && !view.research && <p>Архив для этого сценария отсутствует.</p>}
      </>}
    </div>
  </section>;
}

export function HydroMeteo({ snapshot }: { snapshot: Snapshot }) {
  return <HydroMeteoPanel key={snapshot.snapshot_id} snapshot={snapshot}/>;
}
