import { useId, useState } from "react";
import type { Option, Risk } from "./contracts";
import { BasinMap } from "./BasinMap";
import { Icon } from "./icons";
import { nodeLabel, optionStatus } from "./presentation";

const river = "M-38 431C18 429 30 377 82 379S145 412 187 373C223 340 234 293 280 293S335 348 386 328C426 312 414 247 457 227S523 255 557 234C585 215 569 175 608 153S672 187 708 174C745 160 730 120 775 112S823 133 854 111C879 93 891 53 925 47S975 69 1021 25";
const course = "M118 385C146 394 164 394 187 373C223 340 234 293 280 293S335 348 386 328C426 312 414 247 457 227S523 255 557 234C585 215 569 175 608 153S672 187 708 174C745 160 730 120 775 112C792 109 803 114 818 117";
const hazard = "M449 231C487 205 523 255 557 234C575 221 571 202 579 184";
const alternate = "M118 385C205 420 268 368 341 355C418 342 427 292 495 282C565 271 610 231 656 215S747 134 818 117";
const tributaries = [
  "M-11 149C76 173 64 238 145 242S194 303 251 312", "M273 -10C221 82 365 103 307 177S284 252 306 303",
  "M519 -29C464 43 533 97 468 127S438 179 466 226", "M747 -26C777 45 735 63 754 117",
  "M1010 257C905 192 947 135 854 111", "M1004 386C914 347 904 271 833 282S743 220 706 173",
  "M478 470C512 410 573 424 590 356S625 257 573 215", "M248 470C252 420 322 407 331 335",
  "M-45 297C75 309 63 364 82 379", "M733 469C697 407 754 347 700 322S640 300 632 251",
];
const contours = [
  "M-60 55C72 57 43 144 150 155S187 267 255 241 345 151 413 196 438 329 534 320 696 207 734 279 699 397 827 392 953 333 1043 376",
  "M-97 110C38 115 50 204 130 208S191 321 262 269 330 221 368 245 397 366 474 356 627 260 667 330 697 467 869 427 998 370 1092 412",
  "M-110 -1C33 -21 142 47 183 94S209 197 279 168 371 74 441 113 506 205 577 183 638 111 700 161 744 292 817 307 948 253 1040 266",
];

export function RouteMap({ basin, risk, alternateOption, basinView, onBasinViewChange, showRisk }: {
  basin: string;
  risk: Risk | null;
  alternateOption?: Option;
  basinView: boolean;
  onBasinViewChange: (value: boolean) => void;
  showRisk: () => void;
}) {
  const [zoom, setZoom] = useState(1);
  const grid = useId();
  const actions = risk?.baseline.actions ?? [];
  const origin = actions[0]?.origin;
  const destination = actions.at(-1)?.destination;
  const hasRoute = Boolean(origin && destination);
  const hasRisk = Boolean(hasRoute && risk?.shortfall_kg !== 0);
  const hasAlternative = Boolean(hasRoute && alternateOption?.actions.length && alternateOption.status !== "excluded");
  return <section className="panel route-panel" aria-labelledby="map-title">
    <div className="panel-header">
      <div className="panel-title"><span className="heading-icon blue"><Icon name="map" /></span><div><h2 id="map-title">Маршрут поставки</h2><p>{origin && destination ? `${nodeLabel(origin)} → ${nodeLabel(destination)}` : "Схема выбранного коридора"}</p></div></div>
      <div className="segmented" aria-label="Вид карты">
        <button type="button" aria-pressed={!basinView} onClick={() => onBasinViewChange(false)}>Рейс</button>
        <button type="button" aria-pressed={basinView} onClick={() => onBasinViewChange(true)}>Бассейн</button>
      </div>
    </div>
    {basinView ? <BasinMap basin={basin}/> : <>
    <div className="map-frame">
      <div className="map-drawing" style={{ transform: `scale(${zoom})` }}>
        <svg viewBox="0 0 1000 460" preserveAspectRatio="none" className="route-drawing" role="img" aria-label={`${basin}. Условная маршрутная схема без масштаба`}>
          <defs><pattern id={grid} width="49" height="46" patternUnits="userSpaceOnUse"><path d="M49 0H0V46" fill="none" stroke="#d7dee8" strokeWidth="1" strokeDasharray="2 4"/></pattern></defs>
          <rect width="1000" height="460" fill="#edf2f2"/>
          <g aria-hidden="true">
            <path d="M0 0h520Q380 18 305 88T0 123Z M1000 460H554Q558 403 625 367T1000 323Z M1000 85Q812 21 753 82T651 193Q671 211 719 197T827 144 1000 183Z" fill="#e6edeb"/>
            <rect width="1000" height="460" fill={`url(#${grid})`}/>
            <g fill="none" stroke="#dce6e4" strokeWidth="1.1">{[0, 12, 24, 36, 48, 60].map(offset => <g key={offset} transform={`translate(${offset * 0.6} ${offset})`}>{contours.map(d => <path key={d} d={d}/>)}</g>)}</g>
            <path d="M137 153c17-17 55-17 72-1s-6 26-28 25-60-9-44-24ZM770 341c25-25 55-27 79-19s4 26-18 25-71 16-61-6ZM593 65c16-16 51-8 54 3s-31 13-48 12-15-7-6-15Z" fill="#dae7ef"/>
          </g>
          <g fill="none" stroke="#d5e5f1" strokeWidth="5" strokeLinecap="round">{tributaries.map(d => <path key={d} d={d}/>)}</g>
          <path d={river} fill="none" stroke="#d1e4f2" strokeWidth="25" strokeLinecap="round"/>
          <path d={river} fill="none" stroke="#b6d2e8" strokeWidth="2" strokeLinecap="round"/>
          {hasRoute && <g fill="none" strokeLinecap="round">
            <path d={course} stroke="white" strokeWidth="9"/><path d={course} stroke="#3662d8" strokeWidth="5"/>
            {hasAlternative && <path d={basin === "Яна" ? course : alternate} stroke="#177c6e" strokeWidth="5" strokeDasharray="9 8"/>}
            {hasRisk && <><path d={hazard} stroke="white" strokeWidth="9"/><path d={hazard} stroke="#bd5b2a" strokeWidth="5" strokeDasharray="1 8"/></>}
          </g>}
        </svg>
        <span className="river-label">р. {basin}</span>
        {hasRoute && <>
          <span className="map-marker origin"><i aria-hidden="true"/><span>{nodeLabel(origin!)}</span></span>
          <span className="map-marker destination"><i aria-hidden="true"/><span>{nodeLabel(destination!)}</span></span>
          {hasRisk && <button className="map-issue" type="button" onClick={showRisk} title={risk?.segment}><Icon name="alert" size={16}/><span>Участок риска</span></button>}
        </>}
      </div>
      <span className="map-label">Схема без масштаба</span>
      <div className="map-tools" aria-label="Масштаб схемы">
        <button type="button" onClick={() => setZoom(Math.min(1.6, zoom + .2))} disabled={zoom >= 1.59} aria-label="Увеличить"><Icon name="plus" size={17}/></button>
        <button type="button" onClick={() => setZoom(Math.max(1, zoom - .2))} disabled={zoom <= 1} aria-label="Уменьшить"><Icon name="minus" size={17}/></button>
        <button type="button" onClick={() => setZoom(1)} aria-label="Сбросить масштаб"><Icon name="reset" size={17}/></button>
      </div>
    </div>
    <div className="map-footer">
      {hasRoute ? <><span><i className="line-key"/>Исходный рейс</span>{hasRisk && <span><i className="line-key orange"/>Участок риска</span>}{hasAlternative && <span><i className="line-key green"/>{alternateOption?.label} · {basin === "Яна" ? "тот же участок" : optionStatus[alternateOption!.status]}</span>}</> : <span>Плечи для этого среза отсутствуют</span>}
    </div>
    </>}
  </section>;
}
