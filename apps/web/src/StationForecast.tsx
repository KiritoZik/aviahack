import { useEffect, useState } from "react";
import { fetchStationLevelForecast } from "./api";
import type { Snapshot, StationLevelForecast } from "./contracts";
import { Forecast, SourceLink } from "./Forecast";
import { WaterQuality } from "./WaterQuality";
import { date, number, stamp } from "./presentation";

export function StationForecast({ snapshot, onShowRisk }: { snapshot: Snapshot; onShowRisk?: () => void }) {
  const [state, setState] = useState<{ snapshotId: string; report?: StationLevelForecast; failed?: boolean }>();
  useEffect(() => {
    const request = new AbortController();
    fetchStationLevelForecast(snapshot, request.signal).then(report => {
      if (!request.signal.aborted) setState({ snapshotId: snapshot.snapshot_id, report });
    }).catch(() => {
      if (!request.signal.aborted) setState({ snapshotId: snapshot.snapshot_id, failed: true });
    });
    return () => request.abort();
  }, [snapshot]);

  const current = state?.snapshotId === snapshot.snapshot_id ? state : undefined;
  const report = current?.report;
  const latest = report?.latest;
  const items = report?.forecast ? [report.forecast, ...snapshot.evidence] : snapshot.evidence;
  const notice = <div role="status" aria-live="polite">
    {!current && <p className="muted">Загрузка наблюдений гидропоста…</p>}
    {current?.failed && <p className="muted">Наблюдения гидропоста сейчас недоступны.</p>}
    {latest && <p><strong>{report?.river} · гидропост {report?.gauge}</strong>, <time dateTime={latest.day}>{date(latest.day)}</time> · {number.format(latest.level_cm)} см над нулём поста<br/>
      <small>Наблюдение источника · доступно с <time dateTime={latest.known_at}>{stamp(latest.known_at)}</time> · {report?.observation_count} наблюдений к срезу · <SourceLink source={latest.source_ref} label="Бюллетень РЕЧ-22"/></small>
    </p>}
    {report?.availability_basis && <p className="muted">{report.availability_basis} Уровень характеризует гидропост. Глубина и осадка учебного рейса в расчёте задаются отдельно.</p>}
    {report?.missing_reason === "stale_observations" && <p className="muted">Наблюдение устарело для выпуска нового прогноза.</p>}
    {report?.missing_reason === "no_known_observations" && <p className="muted">К выбранному срезу публикаций поста ещё нет.</p>}
  </div>;
  const preferred = snapshot.scenario_id.startsWith("demo-indigirka") ? snapshot.point : "yana-depth";
  return <>
    <Forecast items={items} depthWindows={snapshot.depth_windows} notice={notice} onShowRisk={onShowRisk}/>
    <WaterQuality preferred={preferred}/>
  </>;
}
