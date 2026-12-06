import { useId, useLayoutEffect, useRef, useState, type ReactNode, type KeyboardEvent, type PointerEvent } from "react";
import { basinData, type BasinData, type BasinPlace, type Position } from "./basin-data";
import type { Action } from "./contracts";
import { Icon } from "./icons";

const kmPerDegree = 111.195;
const coordinateFormat = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 3 });
const maxZoom = 8;
const relief = { west: 119, east: 157, south: 58, north: 78 };
const stationOffsetAngles = [0, Math.PI, Math.PI / 4, -Math.PI / 4, Math.PI * 3 / 4, -Math.PI * 3 / 4];

export type AtlasStation = {
  id: string;
  label: string;
  river: string;
  position: Position;
  riverDirection: Position;
};

export type AtlasReach = {
  id: string;
  nodes: [origin: string, destination: string];
  coordinates: Position[];
  layer: "baseline" | "alternative";
  mode?: Action["mode"];
  risk?: boolean;
  label?: string;
};

function bounds(points: Position[]) {
  const x = points.map(([longitude]) => longitude);
  const y = points.map(([, latitude]) => latitude);
  return [Math.min(...x), Math.min(...y), Math.max(...x), Math.max(...y)];
}

function fitProjection(points: Position[], width: number, height: number, region: boolean, compact: boolean) {
  const [west, south, east, north] = bounds(points);
  const longitude = (west + east) / 2;
  const latitude = (north + south) / 2;
  const longitudeKm = kmPerDegree * Math.cos(latitude * Math.PI / 180);
  const scale = Math.min(
    (width - (region ? Math.min(width * .17, 106) : Math.min(width * .36, 200))) / Math.max((east - west) * longitudeKm, 1),
    // Leave both terminals between the mobile search card and the bottom tools.
    Math.max(height - (compact ? (region ? 260 : 410) : 110), height * (compact && !region ? .32 : .45))
      / Math.max((north - south) * kmPerDegree, 1),
  );

  return { longitude, latitude, longitudeKm, scale };
}

function nearestOnLine(line: Position[], place: Position, longitudeFactor: number) {
  let nearest = { index: 0, distance: Infinity, point: line[0], step: 0 };

  for (let index = 0; index < line.length - 1; index++) {
    const start = line[index];
    const end = line[index + 1];
    const dx = (end[0] - start[0]) * longitudeFactor;
    const dy = end[1] - start[1];
    const length = dx * dx + dy * dy;
    const step = length ? Math.max(0, Math.min(1, ((place[0] - start[0]) * longitudeFactor * dx + (place[1] - start[1]) * dy) / length)) : 0;
    const point: Position = [start[0] + (end[0] - start[0]) * step, start[1] + dy * step];
    const distance = Math.hypot((place[0] - point[0]) * longitudeFactor, place[1] - point[1]) * kmPerDegree;
    if (distance < nearest.distance) nearest = { index, distance, point, step };
  }

  return nearest;
}

export function locateOnRiver(lines: Position[][], position: Position) {
  const longitudeFactor = Math.cos(position[1] * Math.PI / 180);
  const nearest = lines.map(line => ({ line, ...nearestOnLine(line, position, longitudeFactor) }))
    .reduce((best, candidate) => candidate.distance < best.distance ? candidate : best);
  const [lon, lat] = nearest.line[nearest.index];
  const [nextLon, nextLat] = nearest.line[nearest.index + 1];
  const riverDirection: Position = [nextLon - lon, nextLat - lat];
  return { position: nearest.point, riverDirection };
}

export function overviewReach(data: BasinData, origin: BasinPlace, destination: BasinPlace): Position[] | undefined {
  const longitudeFactor = Math.cos((origin.position[1] + destination.position[1]) * Math.PI / 360);
  const candidates = data.lines.map(line => ({
    line,
    from: nearestOnLine(line, origin.position, longitudeFactor),
    to: nearestOnLine(line, destination.position, longitudeFactor),
  }));
  const best = candidates
    .filter(({ from, to }) => Math.max(from.distance, to.distance) <= 10)
    .sort((a, b) => a.from.distance + a.to.distance - b.from.distance - b.to.distance)[0];
  if (!best) return undefined;

  const { line, from, to } = best;
  const reverse = from.index + from.step > to.index + to.step;
  const start = reverse ? to : from;
  const end = reverse ? from : to;
  const path = [start.point, ...line.slice(start.index + 1, end.index + 1), end.point];
  return reverse ? path.reverse() : path;
}

const formatCoordinate = (value: number, suffix: string) => `${coordinateFormat.format(value)}° ${suffix}`;

function scaleDistance(km: number) {
  const order = 10 ** Math.floor(Math.log10(km));
  return order * ([5, 2, 1].find(step => step * order <= km) ?? 1);
}

function gridValues(min: number, max: number, interval: number) {
  return Array.from({ length: Math.max(0, Math.floor(max / interval) - Math.ceil(min / interval) + 1) },
    (_, index) => (Math.ceil(min / interval) + index) * interval);
}

export function AtlasCanvas({ basin, data, reaches = [], stations = [], selected, onSelect, route = false, dashboard, search }: {
  basin: string;
  data: BasinData;
  reaches?: AtlasReach[];
  stations?: AtlasStation[];
  selected?: string;
  onSelect?: (id: string) => void;
  route?: boolean;
  dashboard?: boolean;
  search?: (focus: (point: Position, station?: boolean) => void) => ReactNode;
}) {
  const instructions = useId();
  const element = useRef<HTMLDivElement>(null);
  const drag = useRef<{ id: number; x: number; y: number; origin: Position; moved: boolean } | null>(null);
  const suppressClick = useRef(false);
  const [{ width, height }, setSize] = useState({ width: 640, height: 360 });
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState<Position>([0, 0]);
  const [dragging, setDragging] = useState(false);

  useLayoutEffect(() => {
    const viewport = element.current;
    if (!viewport) return;
    const resize = () => setSize({ width: Math.max(viewport.clientWidth, 200), height: viewport.clientHeight });
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(viewport);
    return () => observer.disconnect();
  }, []);

  const routeNodes = new Set(reaches.flatMap(reach => reach.nodes));
  const anchors = data.places.filter(place => place.node && routeNodes.has(place.node));
  const regional = dashboard && !route;
  const fit: Position[] = regional ? [[133.9, 65.85], [148.9, 72.05]] : route && reaches.length
    ? [...reaches.flatMap(reach => reach.coordinates), ...anchors.map(place => place.position)]
    : [...data.lines.flat(), ...data.places.map(place => place.position)];
  const { longitude, latitude, longitudeKm, scale: fitScale } = fitProjection(fit, width, height, !!regional, !!dashboard && width <= 830);
  // Constrain both the initial fit and subsequent pans to the georeferenced raster.
  const reliefWidth = (relief.east - relief.west) * longitudeKm;
  const reliefHeight = (relief.north - relief.south) * kmPerDegree;
  const baseScale = dashboard ? Math.max(fitScale, (width + 2) / reliefWidth, (height + 2) / reliefHeight) : fitScale;
  const scale = baseScale * zoom;
  const stationDetailZoom = Math.min(maxZoom, Math.max(1.25 ** 2, width / (baseScale * 550), height / (baseScale * 750)));
  const [west, south, east, north] = bounds(data.places.map(place => place.position));
  const offset = constrainPan(pan[0], pan[1]);
  const centerX = width / 2 + offset[0] * scale;
  const centerY = height / 2 + offset[1] * scale;
  const project = ([lon, lat]: Position): Position => [
    centerX + (lon - longitude) * longitudeKm * scale,
    centerY - (lat - latitude) * kmPerDegree * scale,
  ];
  const coordinates = (points: Position[]) => points.map(point => project(point).map(value => value.toFixed(1)).join(",")).join(" ");
  const scaleKm = scaleDistance(Math.min(width * .22, 107) / scale);
  const scaleWidth = scaleKm * scale;
  const longitudeStep = scaleDistance(155 / (longitudeKm * scale));
  const latitudeStep = scaleDistance(110 / (kmPerDegree * scale));
  const longitudes = gridValues(longitude - centerX / (longitudeKm * scale), longitude + (width - centerX) / (longitudeKm * scale), longitudeStep);
  const latitudes = gridValues(latitude - (height - centerY) / (kmPerDegree * scale), latitude + centerY / (kmPerDegree * scale), latitudeStep);

  function courseMarker(points: Position[]) {
    const middle = Math.floor(points.length / 2);
    const [x, y] = project(points[middle]);
    const [startX, startY] = project(points[Math.max(0, middle - 2)]);
    const [endX, endY] = project(points[Math.min(middle + 2, points.length - 1)]);
    const bearing = Math.atan2(endY - startY, endX - startX) * 180 / Math.PI;
    return `translate(${x} ${y}) rotate(${bearing})`;
  }

  const stationMarkers = [];
  if (dashboard && zoom >= stationDetailZoom && stations.length) {
    const settlements = data.places.map(place => project(place.position))
      .filter(([x, y]) => x >= 7 && x <= width - 7 && y >= 28 && y <= height - 25);
    const anchors = stations.map(station => ({ station, point: project(station.position) }))
      .filter(({ point: [x, y] }) => x >= 12 && x <= width - 12 && y >= 28 && y <= height - 25);
    const occupied = [...settlements, ...anchors.map(({ point }) => point)];
    for (const { station, point: [x, y] } of anchors) {
      let displacement: Position = [0, 0];
      if (settlements.some(([sx, sy]) => Math.hypot(x - sx, y - sy) < 24)) {
        const [lon, lat] = station.riverDirection;
        const normal = Math.atan2(-lat * kmPerDegree, lon * longitudeKm) + Math.PI / 2;
        const candidates = [28, 38, 48].flatMap(radius => stationOffsetAngles.map((angle): Position =>
          [radius * Math.cos(normal + angle), radius * Math.sin(normal + angle)]));
        displacement = candidates.find(([dx, dy]) => {
          const px = x + dx;
          const py = y + dy;
          return px >= 14 && px <= width - 14 && py >= 28 && py <= height - 25
            && occupied.every(([mx, my]) => Math.hypot(px - mx, py - my) >= 24);
        }) ?? displacement;
        occupied.push([x + displacement[0], y + displacement[1]]);
      }
      const [dx, dy] = displacement;
      stationMarkers.push(<g key={station.id}
        {...interactive(station.id, `Гидропост ${station.label}, река ${station.river}`)}
        className="atlas-map-object atlas-map-hydro" transform={`translate(${x} ${y})`}>
        <title>Гидропост {station.label}</title>
        {(dx !== 0 || dy !== 0) && <>
          <path className="atlas-hydro-leader" d={`M0 0L${dx} ${dy}`}/>
          <circle className="atlas-hydro-anchor" r={2.5}/>
        </>}
        <g transform={`translate(${dx} ${dy})`}>
          <circle className="atlas-hit" r={14}/>
          <circle className="atlas-hydro-pin" r={10}/>
          <path className="atlas-hydro-wave" d="M-5-2q2.5-2 5 0t5 0M-5 2q2.5-2 5 0t5 0"/>
        </g>
      </g>);
    }
  }

  function constrainPan(x: number, y: number, atScale = scale): Position {
    if (dashboard) {
      const halfWidth = (width / 2 + 1) / atScale;
      const halfHeight = (height / 2 + 1) / atScale;
      return [
        Math.max(halfWidth - (relief.east - longitude) * longitudeKm, Math.min((longitude - relief.west) * longitudeKm - halfWidth, x)),
        Math.max(halfHeight - (latitude - relief.south) * kmPerDegree, Math.min((relief.north - latitude) * kmPerDegree - halfHeight, y)),
      ];
    }
    const maxX = Math.max(width * .38 / baseScale, (east - longitude) * longitudeKm, (longitude - west) * longitudeKm);
    const maxY = Math.max(height * .38 / baseScale, (north - latitude) * kmPerDegree, (latitude - south) * kmPerDegree);
    return [Math.max(-maxX, Math.min(maxX, x)), Math.max(-maxY, Math.min(maxY, y))];
  }

  function adjustZoom(step: number, x = 0, y = 0) {
    const next = Math.max(1, Math.min(maxZoom, zoom * 1.25 ** step));
    const delta = (1 / next - 1 / zoom) / baseScale;
    setPan(constrainPan(offset[0] + x * delta, offset[1] + y * delta, next * baseScale));
    setZoom(next);
  }

  function focus([lon, lat]: Position, station = false) {
    const next = Math.max(station ? stationDetailZoom : 1.25 ** 2, zoom);
    setPan(constrainPan((longitude - lon) * longitudeKm, (lat - latitude) * kmPerDegree, next * baseScale));
    setZoom(next);
  }

  function reset() {
    setPan([0, 0]);
    setZoom(1);
  }

  function interactive(id: string, label: string) {
    return {
      role: "button", tabIndex: 0, "aria-label": label, "aria-pressed": selected === id,
      onClick: () => { if (!suppressClick.current) onSelect?.(id); },
      onKeyDown: (event: KeyboardEvent<SVGGElement>) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onSelect?.(id);
        }
      },
    };
  }

  function useKeys(event: KeyboardEvent<HTMLDivElement>) {
    if (event.target !== event.currentTarget) return;
    const arrows: Record<string, Position> = { ArrowLeft: [.12, 0], ArrowRight: [-.12, 0], ArrowUp: [0, .12], ArrowDown: [0, -.12] };
    const delta = arrows[event.key];
    if (delta) setPan(constrainPan(offset[0] + delta[0] * width / scale, offset[1] + delta[1] * height / scale));
    else if (event.key === "+" || event.key === "=") adjustZoom(1);
    else if (event.key === "-") adjustZoom(-1);
    else if (event.key === "Home" || event.key === "0") reset();
    else return;
    event.preventDefault();
  }

  function beginDrag(event: PointerEvent<HTMLDivElement>) {
    if (!event.isPrimary || event.button !== 0 || (event.target as Element).closest("button, input, form")) return;
    suppressClick.current = false;
    drag.current = { id: event.pointerId, x: event.clientX, y: event.clientY, origin: offset, moved: false };
  }

  function moveDrag(event: PointerEvent<HTMLDivElement>) {
    const active = drag.current;
    if (!active || active.id !== event.pointerId) return;
    const dx = event.clientX - active.x;
    const dy = event.clientY - active.y;
    if (!active.moved && Math.hypot(dx, dy) < 7) return;
    if (!active.moved) {
      active.moved = true;
      suppressClick.current = true;
      event.currentTarget.setPointerCapture(event.pointerId);
      setDragging(true);
    }
    setPan(constrainPan(active.origin[0] + dx / scale, active.origin[1] + dy / scale));
  }

  function stopDrag() {
    drag.current = null;
    setDragging(false);
  }

  return <div
    ref={element}
    className={`atlas-canvas${dragging ? " is-dragging" : ""}${zoom > 1 ? " is-zoomed" : ""}`}
    role="group"
    tabIndex={0}
    aria-label={regional ? "Яна и Индигирка" : dashboard && route ? "Маршрут рейса" : route ? `Маршрут на карте, река ${basin}` : `Обзор реки ${basin}`}
    aria-describedby={instructions}
    onKeyDown={useKeys}
    onWheel={event => {
      if (!dashboard || (event.target as Element).closest("form")) return;
      const box = event.currentTarget.getBoundingClientRect();
      adjustZoom(event.deltaY < 0 ? 1 : -1, event.clientX - box.left - width / 2, event.clientY - box.top - height / 2);
    }}
    onPointerDown={beginDrag}
    onPointerMove={moveDrag}
    onPointerUp={stopDrag}
    onPointerCancel={stopDrag}
    onLostPointerCapture={stopDrag}
  >
    <span id={instructions} className="atlas-visually-hidden">Стрелки перемещают карту, плюс и минус меняют масштаб, Home восстанавливает вид.</span>
    <svg viewBox={`0 0 ${width} ${height}`} className="atlas-svg" aria-hidden={!dashboard}>
      {dashboard && <image className="atlas-relief" href="/northeast-relief.png"
        x={project([relief.west, relief.north])[0]} y={project([relief.west, relief.north])[1]}
        width={reliefWidth * scale} height={reliefHeight * scale} preserveAspectRatio="none"/>}
      <g className="atlas-graticule">
        {longitudes.map(value => {
          const [x] = project([value, latitude]);
          return <g key={value}><path d={`M${x} 0v${height}`}/>{x > scaleWidth + 34 && x < width - 73 && <text x={x + 5} y={height - 10}>{formatCoordinate(value, "в. д.")}</text>}</g>;
        })}
        {latitudes.map(value => {
          const [, y] = project([longitude, value]);
          return <g key={value}><path d={`M0 ${y}h${width}`}/>{y > 52 && y < height - 51 && <text x={12} y={y - 4}>{formatCoordinate(value, "с. ш.")}</text>}</g>;
        })}
      </g>
      <g className="atlas-context" fill="none">
        {data.context.map(feature => <g key={feature.label}>
          {feature.lines.map((line, index) => <polyline key={index} points={coordinates(line)}/>) }
        </g>)}
      </g>
      <g className="atlas-river" fill="none">
        {data.lines.map((line, index) => <polyline key={index} points={coordinates(line)}/>)}
      </g>
      <g fill="none">
        {reaches.map(reach => <polyline key={reach.id} className="atlas-reach-outline" points={coordinates(reach.coordinates)}/>)}
        {reaches.map(reach => <polyline key={reach.id} className={`atlas-reach atlas-reach--${reach.layer} ${reach.mode ? "atlas-reach--" + reach.mode : ""} ${reach.id === selected ? "is-selected" : ""}`} points={coordinates(reach.coordinates)}/>)}
        {reaches.filter(reach => reach.risk).map(reach => <polyline key={reach.id} className="atlas-risk-line" points={coordinates(reach.coordinates)}/>)}
        {!dashboard && reaches.map(reach => <path key={reach.id} className="atlas-course-marker" transform={courseMarker(reach.coordinates)} d="M -5 -5 L 6 0 L -5 5 Z"/>)}
        {reaches.map(reach => <polyline key={reach.id} className="atlas-reach-target" points={coordinates(reach.coordinates)} onClick={() => {
          if (!suppressClick.current) onSelect?.(reach.id);
        }}/>)}
      </g>
      {regional && <>
        <text className="atlas-water-label" x={project([133.94, 69.42])[0]} y={project([133.94, 69.42])[1]}>Яна</text>
        <text className="atlas-water-label" x={project([146.55, 68.02])[0]} y={project([146.55, 68.02])[1]}>Индигирка</text>
        <text className="atlas-water-label atlas-sea-label" x={project([144, 72.65])[0]} y={project([144, 72.65])[1]}>Восточно-Сибирское море</text>
      </>}
      {data.places.map(place => {
        const [x, y] = project(place.position);
        if (x < 7 || x > width - 7 || y < 28 || y > height - 25) return null;
        const isAnchor = anchors.includes(place);
        const roadStart = place.node === "ust-kuyga" && reaches.some(reach => reach.mode === "road");
        const preferLeft = (regional && place.node === "severny") || roadStart;
        const align = (preferLeft && x > 104) || x > width * .54 ? -1 : 1;
        const compact = regional && width < 620 && zoom < 1.6;
        const labelY = compact && place.node === "kazachye" ? -9 : roadStart && align === 1 ? 9 : 0;
        if (dashboard) return <g key={place.id} {...interactive("place:" + place.id, "Населённый пункт " + place.label)}
          className={`atlas-map-object atlas-map-place${isAnchor ? " is-anchor" : ""}`} transform={`translate(${x} ${y})`}>
          <circle className="atlas-hit" r={16}/><circle className="atlas-dot" r={isAnchor ? 6 : 4}/>
          {!(compact && !isAnchor && place.node === "severny") &&
            <text x={align * 11} y={labelY} textAnchor={align === 1 ? "start" : "end"} dominantBaseline="central">{place.label}</text>}
        </g>;
        return <g key={place.id} className={`atlas-place${isAnchor ? " atlas-place--anchor" : ""}`}>
          <circle cx={x} cy={y} r={isAnchor ? 6 : 3.5}/>
          <text x={x + align * 11} y={y} textAnchor={align === 1 ? "start" : "end"} dominantBaseline="central">{place.label}</text>
        </g>;
      })}
      {dashboard && reaches.map(reach => <g key={reach.id}
        {...interactive(reach.id, (reach.risk ? "Участок риска " : "Участок ") + reach.label)}
        className={`atlas-map-object atlas-map-reach${reach.mode === "road" ? " is-road" : ""}${reach.risk ? " is-risk" : ""}`}
        transform={reach.risk ? courseMarker(reach.coordinates).split(" rotate")[0] : courseMarker(reach.coordinates)}>
        <circle className="atlas-hit" r={17}/><circle className="atlas-dot" r={reach.risk ? 10 : 9}/>
        <path className="atlas-marker-symbol" d={reach.risk ? "M0 -4v5m0 3v.2" : "M-3 -4l5 4-5 4"}/>
      </g>)}
      {stationMarkers}
      <g className="atlas-scale" transform={`translate(15 ${height - 19})`}>
        <path d={`M0 4V0h${scaleWidth}v4`}/>
        <text x={scaleWidth / 2} y="-6" textAnchor="middle">{coordinateFormat.format(scaleKm)} км</text>
      </g>
    </svg>
    {search?.(focus)}
    {!dashboard && <span className="atlas-map-label">{route ? "Обзорная карта" : "Обзор бассейна"}<b>р. {basin}</b></span>}
    <span className="atlas-north" data-map-utility="" aria-label="Север вверху"><span>С</span><svg width="13" height="19" viewBox="0 0 13 19" aria-hidden="true"><path d="M6.5 0 13 18 6.5 14 0 18Z" fill="currentColor"/><path d="M6.5 2v12L2 17Z" fill="#8095a3"/></svg></span>
    <div className="atlas-tools" data-map-utility="" role="group" aria-label="Управление картой">
      <button type="button" onClick={() => adjustZoom(1)} disabled={zoom >= maxZoom} aria-label="Увеличить масштаб" title="Увеличить масштаб"><Icon name="plus" size={17}/></button>
      <button type="button" onClick={() => adjustZoom(-1)} disabled={zoom === 1} aria-label="Уменьшить масштаб" title="Уменьшить масштаб"><Icon name="minus" size={17}/></button>
      <button type="button" onClick={reset} aria-label="Вернуть исходный вид" title="Вернуть исходный вид"><Icon name="reset" size={17}/></button>
    </div>
  </div>;
}

export function AtlasSources({ data, coordinates = false }: { data: BasinData; coordinates?: boolean }) {
  return <figcaption className="atlas-sources">
    <details>
      <summary>Источники карты</summary>
      <p>Русло 1:10 млн · <a href="https://www.naturalearthdata.com/downloads/10m-physical-vectors/10m-rivers-lake-centerlines/">Natural Earth</a></p>
      <p>Населённые пункты · <a href="https://www.geonames.org/">GeoNames</a> и участники, <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a></p>
      {data.places.some(place => place.id === "deputatsky") && <p>Рельеф · <a href="https://github.com/tilezen/joerd/blob/master/docs/attribution.md">Mapzen Terrain Tiles, данные высот</a></p>}
      {coordinates && <table>
        <thead><tr><th scope="col">Место</th><th scope="col">Широта, ° с. ш.</th><th scope="col">Долгота, ° в. д.</th></tr></thead>
        <tbody>{data.places.map(({ id, label, position: [longitude, latitude] }) => <tr key={id}>
          <th scope="row"><a href={id === "deputatsky" ? "https://ru.wikipedia.org/wiki/Депутатский" : `https://www.geonames.org/${id}/`}>{label}</a></th><td>{coordinateFormat.format(latitude)}</td><td>{coordinateFormat.format(longitude)}</td>
        </tr>)}</tbody>
      </table>}
    </details>
  </figcaption>;
}

export function BasinMap({ basin }: { basin: string }) {
  const data = basinData[basin];
  if (!data) return <p className="atlas-empty">Обзорная география бассейна пока отсутствует.</p>;

  return <figure className="atlas-figure">
    <AtlasCanvas key={basin} basin={basin} data={data}/>
    <div className="atlas-legend"><span><i className="atlas-key atlas-key--river"/>Обобщённое русло</span><span><i className="atlas-key atlas-key--context"/>Соседние реки</span><span><i className="atlas-key atlas-key--place"/>Населённый пункт</span></div>
    <AtlasSources data={data} coordinates/>
  </figure>;
}
