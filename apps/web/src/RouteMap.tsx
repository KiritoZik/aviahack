import { useId, useState } from "react";
import type { Action, Option, Risk } from "./contracts";
import { AtlasCanvas, AtlasSources, BasinMap, overviewReach, type AtlasReach } from "./BasinMap";
import { basinData, yanaWaterway, type Position } from "./basin-data";
import { Icon } from "./icons";
import { modeLabel, nodeLabel, optionStatus, stamp } from "./presentation";
import "./map.css";

const legId = (action: Action) => JSON.stringify([action.segment, action.origin, action.destination, action.mode, action.operation]);
const legTitle = (action: Action) => action.origin === action.destination
  ? nodeLabel(action.origin)
  : `${nodeLabel(action.origin)} → ${nodeLabel(action.destination)}`;

type Leg = {
  id: string;
  action: Action;
  baseline?: Action;
  alternative?: Action;
  geometry?: Position[];
};

function collectLegs(basin: string, baseline: Action[], alternative: Action[]) {
  const legs = new Map<string, Leg>();
  const data = basinData[basin];

  for (const [layer, actions] of [["baseline", baseline], ["alternative", alternative]] as const) {
    for (const action of actions) {
      const id = legId(action);
      const existing = legs.get(id);
      if (existing) {
        existing[layer] = action;
        continue;
      }

      const leg: Leg = { id, action, [layer]: action };
      const isPublishedYana = basin === "Яна" && action.segment === yanaWaterway.segment;
      const isControlCorridor = basin === "Индигирка" && action.segment === "demo-main-channel";
      if (data && action.mode === "river" && action.origin !== action.destination && (isPublishedYana || isControlCorridor)) {
        const origin = data.places.find(place => place.node === action.origin);
        const destination = data.places.find(place => place.node === action.destination);
        if (origin && destination) leg.geometry = overviewReach(data, origin, destination);
      }

      legs.set(id, leg);
    }
  }

  return [...legs.values()];
}

function Scheme({ actions, activeId, select }: {
  actions: Action[];
  activeId?: string;
  select: (id: string) => void;
}) {
  return <ol className="atlas-scheme">
    {actions.map((action, index) => {
      const id = legId(action);
      return <li key={`${id}-${index}`}>
        <button type="button" aria-pressed={id === activeId} onClick={() => select(id)}>
          <Icon name={action.origin === action.destination ? "box" : "route"} size={16}/>
          {legTitle(action)}
        </button>
      </li>;
    })}
  </ol>;
}

function ReachInspector({ leg, hasRisk, alternate, showRisk }: {
  leg: Leg;
  hasRisk: boolean;
  alternate?: Option;
  showRisk: () => void;
}) {
  const published = leg.action.segment === yanaWaterway.segment;
  return <div className="atlas-inspector">
    <div className="atlas-inspector-head">
      <div>
        <span className="atlas-inspector-label">{published ? yanaWaterway.label : leg.action.origin === leg.action.destination ? "Операция в пункте" : "Плечо рейса"}</span>
        <h3>{legTitle(leg.action)}</h3>
      </div>
      {hasRisk && <button className="atlas-risk-button" type="button" onClick={showRisk}><Icon name="alert" size={16}/>К анализу риска</button>}
    </div>
    <p>{published
      ? <>126 км по <a href={yanaWaterway.source}>перечню Росморречфлота</a>. На карте показана обзорная привязка между населёнными пунктами.</>
      : leg.geometry
        ? "Границы коридора — населённые пункты. Параметры рейса и ограничения взяты из учебного сценария."
        : "Положение этапа задано только в учебной схеме."}</p>
    <dl className="atlas-leg-schedule">
      {leg.baseline && <div><dt>Исходный рейс</dt><dd>{stamp(leg.baseline.start)} → {stamp(leg.baseline.end)}</dd></div>}
      {leg.alternative && <div><dt>{alternate?.label ?? "Вариант"}</dt><dd>{stamp(leg.alternative.start)} → {stamp(leg.alternative.end)}</dd></div>}
      {leg.action.origin !== leg.action.destination && <div><dt>Вид транспорта</dt><dd>{modeLabel[leg.action.mode]}</dd></div>}
    </dl>
  </div>;
}

export function RouteMap({ basin, risk, alternateOption, basinView, onBasinViewChange, showRisk }: {
  basin: string;
  risk: Risk | null;
  alternateOption?: Option;
  basinView: boolean;
  onBasinViewChange: (value: boolean) => void;
  showRisk: () => void;
}) {
  const inspectorId = useId();
  const [picked, setPicked] = useState<string>();
  const baseline = risk?.baseline.actions ?? [];
  const alternate = alternateOption?.status !== "excluded" ? alternateOption : undefined;
  const alternative = alternate?.actions ?? [];
  const data = basinData[basin];
  const legs = collectLegs(basin, baseline, alternative);
  const riskLeg = risk?.status !== "fulfilled"
    ? legs.find(leg => leg.baseline?.segment === risk?.segment)
    : undefined;
  const active = legs.find(leg => leg.id === picked) ?? riskLeg ?? legs[0];
  const hasSharedLeg = legs.some(leg => leg.baseline && leg.alternative);
  const hasSchematicAlternative = legs.some(leg => leg.alternative && !leg.geometry);
  const hasSchematicBaseline = legs.some(leg => leg.baseline && !leg.geometry);
  const reaches = legs.flatMap((leg): (AtlasReach & { label: string })[] => leg.geometry ? [{
    id: leg.id,
    label: legTitle(leg.action),
    nodes: [leg.action.origin, leg.action.destination],
    coordinates: leg.geometry,
    layer: leg.baseline ? "baseline" : "alternative",
    risk: riskLeg?.id === leg.id && leg.action.segment === yanaWaterway.segment,
  }] : []);
  const origin = baseline[0]?.origin;
  const destination = baseline.at(-1)?.destination;
  const hasGeography = Boolean(data && reaches.length);

  return <section className="panel route-panel" aria-labelledby="map-title">
    <div className="panel-header">
      <div className="panel-title"><span className="heading-icon blue"><Icon name="map"/></span><div><h2 id="map-title" tabIndex={-1}>Маршрут поставки</h2><p>{origin && destination ? `${nodeLabel(origin)} → ${nodeLabel(destination)}` : basin}</p></div></div>
      <div className="segmented" role="group" aria-label="Вид карты">
        <button type="button" aria-pressed={!basinView} onClick={() => onBasinViewChange(false)}>Рейс</button>
        <button type="button" aria-pressed={basinView} onClick={() => onBasinViewChange(true)}>Бассейн</button>
      </div>
    </div>

    {basinView ? <BasinMap basin={basin}/> : <>
      {hasGeography && data && <figure className="atlas-figure">
        <AtlasCanvas key={basin} basin={basin} data={data} reaches={reaches} selected={active?.id} onSelect={setPicked} route/>
        <div className="atlas-legend">
          <span><i className="atlas-key atlas-key--river"/>Обобщённое русло</span>
          <span><i className="atlas-key atlas-key--baseline"/>Исходный рейс</span>
          {reaches.some(reach => reach.risk) && <span><i className="atlas-key atlas-key--risk"/>Участок риска</span>}
          {reaches.some(reach => reach.layer === "alternative") && <span><i className="atlas-key atlas-key--alternative"/>Выбранный вариант</span>}
        </div>
        <AtlasSources data={data}/>
      </figure>}
      {hasSchematicBaseline && <div className="atlas-schematic-section">
        <h3>Исходный рейс · схема без масштаба</h3>
        <Scheme actions={baseline} activeId={active?.id} select={setPicked}/>
      </div>}
      {reaches.length > 0 && <div className="atlas-segment-controls" role="group" aria-label="Участки на карте">
        {reaches.map(reach => <button key={reach.id} type="button" aria-pressed={reach.id === active?.id} aria-controls={inspectorId}
          onClick={() => setPicked(reach.id)}>
          <Icon name={reach.risk ? "alert" : "route"} size={16}/>
          {reach.risk ? yanaWaterway.label : reach.label}
        </button>)}
      </div>}
      {alternate && <div className="atlas-comparison">
        <div>
          <h3>Сравнение с исходным рейсом</h3>
          <p><strong>{alternate.label}</strong> · {optionStatus[alternate.status]}</p>
          {hasSharedLeg && <p>{legs.every(leg => leg.baseline && leg.alternative) ? "Оба рейса проходят по одному коридору." : "Общие плечи используют одну линию на карте."}</p>}
        </div>
        {hasSchematicAlternative && <div className="atlas-comparison-scheme">
          <h4>Схема варианта без масштаба</h4>
          <Scheme actions={alternative} activeId={active?.id} select={setPicked}/>
        </div>}
      </div>}
      {active ? <div id={inspectorId} role="region" aria-label="Сведения об участке" aria-live="polite">
        <ReachInspector leg={active} hasRisk={riskLeg?.id === active.id} alternate={alternate} showRisk={showRisk}/>
      </div> : <div className="atlas-empty">
        <p>Для выбранного пункта и груза в этом срезе нет моделируемого рейса.</p>
        {data && <button type="button" className="small-button" onClick={() => onBasinViewChange(true)}>Открыть бассейн</button>}
      </div>}
    </>}
  </section>;
}
