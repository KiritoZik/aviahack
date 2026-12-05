import { useEffect, useId, useState } from "react";
import { fetchStationLevelForecast } from "./api";
import type { Action, Evidence, ForecastDay, Option, PassageDepthEstimate, Snapshot, StationLevelForecast } from "./contracts";
import { tripLabel } from "./dispatch-presentation";
import { Icon } from "./icons";
import { date, shortDate, stamp } from "./presentation";
import "./dispatch-depth.css";

const dayMs = 86_400_000;
const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });
const range = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long", timeZone: "UTC" });

const within = (day: string, window: PassageDepthEstimate) => window.first_date <= day && day <= window.last_date;
const dayLabel = (day: string) => new Date(day).getUTCDate();
const rounded = (value: number) => Number(value.toFixed(1));

function depthReports(snapshot: Snapshot) {
  return snapshot.evidence.filter(report => (
    report.kind === "forecast" && report.unit === "см" && /глубин/i.test(report.measure) && report.daily?.length
  )).sort((a, b) => Date.parse(b.issued_at) - Date.parse(a.issued_at));
}

function assessLeg(action: Action, windows: PassageDepthEstimate[], reports: Evidence[]) {
  const report = reports.find(candidate => candidate.segment === action.segment);
  const window = windows.find(candidate => candidate.segment === action.segment
    && Date.parse(candidate.start) === Date.parse(action.start) && Date.parse(candidate.end) === Date.parse(action.end));
  const days = window ? (report?.daily ?? []).filter(day => within(day.day, window)) : [];
  const smallest = days.reduce<ForecastDay | null>((limit, day) => (
    day.cautious_cm !== null && Number.isFinite(day.cautious_cm)
    && (limit?.cautious_cm == null || day.cautious_cm < limit.cautious_cm) ? day : limit
  ), null);
  const count = window ? (Date.parse(window.last_date) - Date.parse(window.first_date)) / dayMs + 1 : 0;
  const complete = count > 0 && new Set(days.map(day => day.day)).size === count
    && days.every(day => day.cautious_cm !== null && Number.isFinite(day.cautious_cm));
  const margin = complete && smallest?.cautious_cm != null && window?.required_depth_cm != null
    ? smallest.cautious_cm - window.required_depth_cm : null;
  return { report, window, smallest, margin };
}

function inspectDepth(snapshot: Snapshot, selected: Option | null) {
  const reports = depthReports(snapshot);
  const windows = (snapshot.depth_windows ?? []).filter(window => window.path_id === selected?.id);
  const legs = (selected?.actions ?? []).filter(action => action.operation === "sail" && (action.mode === "river" || action.mode === "sea"));
  const checks = legs.map(action => assessLeg(action, windows, reports));
  const complete = checks.length > 0 && checks.every(check => check.margin !== null);
  const focus = complete
    ? checks.reduce((limit, check) => (check.margin ?? Infinity) < (limit.margin ?? Infinity) ? check : limit)
    : checks.find(check => check.report && check.margin === null) ?? checks.find(check => check.report) ?? checks[0];
  return {
    report: focus?.report ?? (selected ? undefined : reports[0]),
    window: focus?.window,
    initialDay: focus?.smallest?.day,
    margin: complete && focus?.margin != null ? rounded(focus.margin) : null,
    hasDepth: reports.length > 0 || (snapshot.depth_windows?.length ?? 0) > 0,
  };
}

export function dispatchDepthMargin(snapshot: Snapshot, selected: Option | null): number | null {
  return inspectDepth(snapshot, selected).margin;
}

function depthScale(values: number[]) {
  const min = Math.min(...values);
  const max = Math.max(...values);
  const target = Math.max((max - min) / 3, 1);
  const power = 10 ** Math.floor(Math.log10(target));
  const step = ([1, 2, 2.5, 4, 5, 10].find(factor => factor * power >= target) ?? 10) * power;
  const start = Math.floor(min / step) * step;
  const end = Math.max(start + step, Math.ceil(max / step) * step);
  const ticks = Array.from({ length: Math.round((end - start) / step) + 1 }, (_, index) => start + index * step);
  const bottom = start - step / 4;
  const top = end + step / 4;
  return { ticks, y: (value: number) => 100 * (top - value) / (top - bottom) };
}

function Plot({ days, active, threshold, onDay }: { days: ForecastDay[]; active: ForecastDay; threshold: number | null; onDay: (day: string) => void }) {
  const values = days.flatMap(day => day.cautious_cm === null ? [day.estimate_cm] : [day.estimate_cm, day.cautious_cm]);
  if (threshold !== null) values.push(threshold);
  const { ticks, y } = depthScale(values);
  const x = (index: number) => (index + 0.5) * 100 / days.length;
  const activeIndex = days.findIndex(day => day.day === active.day);
  const contiguous = (index: number) => index > 0 && Date.parse(days[index].day) - Date.parse(days[index - 1].day) === dayMs;
  const line = (key: "estimate_cm" | "cautious_cm") => days.map((day, index) => {
    const value = day[key];
    return value === null ? "" : `${contiguous(index) && days[index - 1][key] !== null ? "L" : "M"}${x(index)},${y(value)}`;
  }).join(" ");
  const shaded = days.every((day, index) => day.cautious_cm !== null && (index === 0 || contiguous(index)));
  const band = shaded ? [...days.map((day, index) => `${x(index)},${y(day.estimate_cm)}`),
    ...days.map((day, index) => `${x(index)},${y(day.cautious_cm ?? day.estimate_cm)}`).reverse()].join(" ") : "";

  return <div className="dispatch-depth-chart" role="group" aria-label="Выбор даты прогноза">
    <div className="dispatch-depth-axis" aria-hidden="true">{ticks.map(tick => <span key={tick} style={{ top: `${y(tick)}%` }}>{number.format(tick)}</span>)}</div>
    <div className="dispatch-depth-plot">
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        {ticks.map(tick => <line key={tick} className="dispatch-depth-gridline" x1="0" x2="100" y1={y(tick)} y2={y(tick)} vectorEffect="non-scaling-stroke"/>)}
        {band && <polygon className="dispatch-depth-band" points={band}/>}
        <line x1={x(activeIndex)} x2={x(activeIndex)} y1="0" y2="100" className="dispatch-depth-selection" vectorEffect="non-scaling-stroke"/>
        {threshold !== null && <line className="dispatch-depth-threshold" x1="0" x2="100" y1={y(threshold)} y2={y(threshold)} vectorEffect="non-scaling-stroke"/>}
        <path className="dispatch-depth-curve" d={line("estimate_cm")} vectorEffect="non-scaling-stroke"/>
        <path className="dispatch-depth-curve cautious" d={line("cautious_cm")} vectorEffect="non-scaling-stroke"/>
      </svg>
      {threshold !== null && <span className="dispatch-depth-threshold-label" style={{ top: `${y(threshold)}%` }}>Порог {number.format(threshold)} см</span>}
      <div className="dispatch-depth-dates">
        {days.map((day, index) => <button key={day.day} type="button" className="dispatch-depth-day"
          aria-pressed={day.day === active.day} aria-label={`${date(day.day)}. Расчёт ${number.format(day.estimate_cm)} см${day.cautious_cm === null ? "" : `, осторожная оценка ${number.format(day.cautious_cm)} см`}`}
          tabIndex={day.day === active.day ? 0 : -1} onClick={() => onDay(day.day)}
          onKeyDown={event => {
            const next = event.key === "ArrowLeft" ? Math.max(index - 1, 0) : event.key === "ArrowRight" ? Math.min(index + 1, days.length - 1)
              : event.key === "Home" ? 0 : event.key === "End" ? days.length - 1 : null;
            if (next === null) return;
            event.preventDefault();
            onDay(days[next].day);
            event.currentTarget.parentElement?.querySelectorAll("button")[next]?.focus();
          }}>
          {day.day === active.day && <>
            <i className="dispatch-depth-point" style={{ top: `${y(day.estimate_cm)}%` }} aria-hidden="true"/>
            {day.cautious_cm !== null && <i className="dispatch-depth-point cautious" style={{ top: `${y(day.cautious_cm)}%` }} aria-hidden="true"/>}
          </>}
          <time dateTime={day.day}>{index === 0 ? shortDate(day.day) : dayLabel(day.day)}</time>
        </button>)}
      </div>
    </div>
  </div>;
}

function DepthReadout({ report, selected, depth, isLevel, latest }: {
  report: Evidence; selected: Option | null; depth: ReturnType<typeof inspectDepth>; isLevel: boolean;
  latest?: StationLevelForecast["latest"];
}) {
  const days = [...(report.daily ?? [])].sort((a, b) => a.day.localeCompare(b.day));
  const [picked, setPicked] = useState(depth.initialDay);
  const active = days.find(day => day.day === picked) ?? days[0];
  if (!active) return null;
  const value = isLevel ? active.estimate_cm : active.cautious_cm ?? active.estimate_cm;
  const window = isLevel ? undefined : depth.window;
  const threshold = window?.required_depth_cm ?? null;
  const outside = window && !within(active.day, window);
  const delta = !outside && active.cautious_cm !== null && threshold !== null && depth.margin !== null
    ? rounded(active.cautious_cm - threshold) : null;
  const tone = delta !== null && delta < 0 ? "bad" : delta !== null && selected?.status === "feasible" ? "good" : "neutral";
  const signal = isLevel
    ? latest ? `Последний уровень ${number.format(latest.level_cm)} см над нулём поста · ${shortDate(latest.day)}` : "Уровень в сантиметрах над нулём поста"
    : outside ? "Дата вне окна выбранного рейса"
    : delta === null ? "Запас глубины на весь переход неизвестен"
    : delta < 0 ? `Дефицит глубины ${number.format(-delta)} см`
    : `Запас глубины ${number.format(delta)} см${selected?.status === "excluded" ? " · рейс исключён" : ""}`;
  const valueLabel = isLevel ? "прогноз уровня на" : active.cautious_cm === null ? "расчётная оценка на" : "осторожная оценка на";

  return <>
    <div className="dispatch-depth-readout" aria-live="polite"><strong>{number.format(value)} <small>см</small></strong><span>{valueLabel} <time dateTime={active.day}>{range.format(new Date(active.day))}</time></span></div>
    <div className="dispatch-depth-legend"><span><i/>Расчётная</span>{days.some(day => day.cautious_cm !== null) && <span><i className="cautious"/>Осторожная</span>}</div>
    <Plot days={days} active={active} threshold={threshold} onDay={setPicked}/>
    <div className={`dispatch-depth-signal ${tone}`} aria-live="polite"><Icon name={tone === "bad" ? "alert" : tone === "good" ? "check" : "info"} size={16}/><span>{signal}</span></div>
  </>;
}

export function DispatchDepth({ snapshot, options, selected, onSelect }: {
  snapshot: Snapshot; options: Option[]; selected: Option | null; onSelect: (id: string) => void;
}) {
  const titleId = useId();
  const depth = inspectDepth(snapshot, selected);
  const [station, setStation] = useState<{ snapshotId: string; report: StationLevelForecast | null }>();
  useEffect(() => {
    if (depth.hasDepth) return;
    const request = new AbortController();
    fetchStationLevelForecast(snapshot, request.signal).then(report => {
      if (!request.signal.aborted) setStation({ snapshotId: snapshot.snapshot_id, report });
    }).catch(() => {
      if (!request.signal.aborted) setStation({ snapshotId: snapshot.snapshot_id, report: null });
    });
    return () => request.abort();
  }, [depth.hasDepth, snapshot]);

  const currentStation = !depth.hasDepth && station?.snapshotId === snapshot.snapshot_id ? station : undefined;
  const level = currentStation?.report;
  const report = depth.report ?? level?.forecast;
  const selectedId = options.some(option => option.id === selected?.id) ? selected?.id ?? "" : "";
  const startDay = report?.daily?.[0]?.day;
  const lastDay = report?.daily?.at(-1)?.day;
  const dates = startDay && lastDay ? range.formatRange(new Date(startDay), new Date(lastDay)) : null;
  const reachNumber = report?.segment.match(/\(№\s*(\d+)/)?.[1];
  const subtitle = reachNumber ? `Участок № ${reachNumber}` : report?.segment ?? (level?.gauge ? `Гидропост ${level.gauge}` : null);
  const empty = depth.hasDepth ? "Нет прогноза глубины по выбранному переходу."
    : level?.missing_reason === "stale_observations" ? "Свежего прогноза уровня для этого среза нет."
    : currentStation ? "Прогноз по участку недоступен." : "Загрузка данных гидропоста…";

  return <section className="dispatch-depth" aria-labelledby={titleId}>
    <div className="dispatch-depth-head">
      <div><h2 id={titleId}>{depth.hasDepth ? "Прогноз глубины" : level?.gauge ? "Уровень воды" : "Прогноз по участку"}</h2>
        {subtitle && <p title={report?.segment}>{subtitle}{dates ? ` · ${dates}` : ""}</p>}
      </div>
      {options.length > 0 && <label className="dispatch-depth-picker">
        <select aria-label="Показать прогноз для рейса" value={selectedId} onChange={event => onSelect(event.target.value)}>
          {!selectedId && <option value="" disabled>Выберите рейс</option>}
          {options.map(option => <option key={option.id} value={option.id}>{tripLabel(option)}</option>)}
        </select><Icon name="down" size={13}/>
      </label>}
    </div>
    <p className="dispatch-depth-stamp">Срез <time dateTime={snapshot.as_of}>{stamp(snapshot.as_of)}</time></p>
    {report?.daily?.length
      ? <DepthReadout key={`${snapshot.snapshot_id}/${selectedId}/${report.segment}`} report={report} selected={selected} depth={depth} isLevel={!depth.hasDepth} latest={level?.latest}/>
      : <div className="dispatch-depth-empty" aria-live="polite">
        {empty}{level?.latest && <p>Последний уровень <strong>{number.format(level.latest.level_cm)} см</strong> над нулём поста · {shortDate(level.latest.day)}.</p>}
      </div>}
  </section>;
}
