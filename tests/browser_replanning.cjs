const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { chromium } = require("playwright");
const { capture } = require("./browser_capture.cjs");
const { readFile } = require("node:fs/promises");
const example = require("../data/fixtures/yana-carrier-104.json");
const receipt = example.first_receipt;
const indSounding = require("../data/fixtures/indigirka-carrier-sounding.json");
const rubles = new Intl.NumberFormat("ru-RU");
const project = process.env.COMPOSE_PROJECT_NAME;
assert.ok(project && project !== "arcticflow", "Укажите отдельный проект Compose с чистой БД");
const address = execFileSync("docker", ["compose", "-p", project, "port", "frontend", "80"], {encoding:"utf8"}).trim();
const base = "http://" + address;
const token = execFileSync("docker", ["compose", "-p", project, "exec", "-T", "backend", "cat", "/var/lib/arcticflow/pilot/token"], {encoding:"utf8"}).trim();
const responseFor = (page, suffix) => page.waitForResponse(response => new URL(response.url()).pathname.endsWith(suffix) && response.request().method() === "POST");
async function finishRequest(response, step) {
  const result = await response;
  assert.ok(result.ok(), step + " HTTP " + result.status() + " " + await result.text());
  return result.json();
}
async function costReport(page, joint) {
  const downloading = page.waitForEvent("download");
  await joint.getByRole("button", {name:"Скачать сравнение затрат"}).click();
  const report = JSON.parse(await readFile(await (await downloading).path(), "utf8"));
  assert.equal(report.direct_change_rub, 68000);
  assert.equal(report.avoided_shortfall_rub, 1200000);
  assert.equal(report.modeled_effect_rub, 1132000);
  assert.deepEqual([report.baseline.delivered_kg, report.chosen.delivered_kg], [4000, 8000]);
  return report;
}
async function auth(page) {
  if (!await page.getByLabel("Ключ локального пилота").count()) return;
  await page.getByLabel("Ключ локального пилота").fill(token);
  await page.getByRole("button", {name: "Открыть журнал"}).click();
}
async function accept(page, acceptance, receipt, document) {
  await acceptance.getByLabel("Принято, кг").fill(String(receipt.accepted_kg));
  await acceptance.getByLabel("Время приёмки, UTC").fill(receipt.occurred_at.slice(0, 16));
  await acceptance.getByLabel("Опубликовано, UTC").fill(receipt.published_at.slice(0, 16));
  await acceptance.getByLabel("Доступно с, UTC").fill(receipt.known_at.slice(0, 16));
  await acceptance.getByLabel("Источник или номер акта").fill(document);
  const actReq = responseFor(page, "/carrier/execution-events");
  await acceptance.getByRole("button", {name:"Записать приёмку"}).click();
  const act = await finishRequest(actReq, document);
  for (const field of ["lot_id", "accepted_kg", "occurred_at", "published_at", "known_at"]) {
    assert.equal(act[field], receipt[field], "Зарегистрированный акт: " + field);
  }
  assert.equal(act.source_ref, document);
}
async function closeEnough(page, accepted, remaining) {
  const fact = page.getByRole("region", {name:"Исполнение партии"}).locator("dl");
  await fact.locator("> div").filter({has:page.getByText("Принято", {exact:true})})
    .getByText(accepted + " т", {exact:true}).waitFor();
  assert.match(await fact.innerText(), new RegExp("Принято\\s+"+accepted+" т\\s+Осталось\\s+"+remaining+" т"));
}
async function checkLimitingDocument(page) {
  // An earlier cutoff keeps these documents independent of the 03:30 booking.
  await page.goto(base + "/?scenario=yana-food-v2&section=carrier&as_of=2026-09-22T03:20:00Z");
  await auth(page);
  const form = page.locator("form").filter({has:page.getByLabel("Новая глубина, см")});
  const sourceA = base + "/api/v1/carrier/demo?first_hour_depth_cm=93";
  for (const [name, depth, start, end, minute, url] of [
    ["A", "93", "00", "01", "16", sourceA],
    ["B", "130", "01", "12", "18", base + "/api/v1/carrier/demo"],
  ]) {
    await page.getByText("Добавить учебный промер", {exact:true}).click();
    await form.getByLabel("Новая глубина, см").fill(depth);
    await form.getByLabel("Время промера, UTC").fill("2026-09-22T03:00");
    await form.getByLabel("Опубликовано, UTC").fill("2026-09-22T03:15");
    await form.getByLabel("Доступно с, UTC").fill("2026-09-22T03:" + minute);
    await form.getByLabel("Действует с, UTC").fill("2026-09-23T" + start + ":00");
    await form.getByLabel("Действует до, UTC").fill("2026-09-23T" + end + ":00");
    await form.getByLabel("Источник промера").fill("Документ " + name + " · " + url);
    const pending = responseFor(page, "/carrier/jobs");
    await form.getByRole("button", {name:"Записать промер и рассчитать"}).click();
    const job = await finishRequest(pending, name);
    await page.waitForURL(location => location.searchParams.get("run_id") === job.id);
    await page.getByRole("heading", {name:"Подтвердить вариант"}).waitFor();
  }
  await page.reload();
  await page.getByRole("heading", {name:"Подтвердить вариант"}).waitFor();
  await page.getByText("Источники и ограничения по участкам", {exact:true}).click();
  const card = page.locator(".carrier-replan-limit").filter({hasText:"Совместный учебный рейс"});
  const basis = card.getByRole("group", {name:"Ограничение по глубине"});
  assert.match(await basis.innerText(), /93 см[\s\S]*1399[\s\S]*00:00[\s\S]*01:00[\s\S]*03:16/);
  const link = basis.getByRole("link", {name:"Документ A"});
  assert.equal(await link.getAttribute("href"), sourceA);
  const details = card.locator("li").filter({hasText:"глубина 93 см"});
  assert.equal(await details.getByRole("link").getAttribute("href"), sourceA);
  const opened = page.waitForEvent("popup");
  await link.click();
  const document = await opened;
  await document.waitForURL(sourceA);
  await document.close();
  console.log("Яна · документ A на 00:00–01:00 совпал в карточке и подробностях после перезагрузки");
}

(async () => {
  const browser = await chromium.launch({channel: process.env.CHROMIUM_CHANNEL, headless: true});
  try {
    const context = await browser.newContext({viewport:{width:1440,height:1000}, serviceWorkers:"block"});
    await context.route(url => url.origin !== base, route => route.abort());
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(base + "/?" + new URLSearchParams({scenario: example.scenario_id, as_of: example.as_of}));
    await page.getByRole("button", {name:"Сводка", exact:true}).click();
    await page.getByRole("button",{name:"Перепланировать общий рейс"}).click();
    assert.match(await page.locator(".carrier-replan-territory").innerText(), /Яна.*Усть-Куйга/);
    const updated = page.locator(".carrier-replan-outcome.is-updated");
    await updated.locator(".carrier-replan-outcome-value strong").getByText("8 т", {exact:true}).waitFor();
    await updated.getByText("7 т", {exact:true}).first().waitFor();
    await page.getByText("Учебная проверка промера", {exact:false}).first().click();
    const hour = page.waitForResponse(response => response.url().includes("demo?first_hour_depth_cm=93"));
    await page.getByRole("button",{name:"Проверить 93 см на один час"}).click();
    const preview = (await (await hour).json()).preview;
    const critical = preview.after.plans.find(plan => plan.strategy === "critical");
    assert.deepEqual([critical.delivered_kg, critical.remaining_kg, critical.direct_cost_rub], [4000, 11000, 68000]);
    await updated.locator(".carrier-replan-outcome-value strong").getByText("4 т", {exact:true}).waitFor();
    await updated.getByText("11 т", {exact:true}).first().waitFor();
    const limits = page.getByText("Источники и ограничения по участкам", {exact:true});
    await limits.click();
    const reach = page.locator(".carrier-replan-limit li").filter({hasText:"глубина 93 см"}).filter({hasText:"1399"}).first();
    await reach.waitFor();
    assert.match(await reach.innerText(), /1399[\s\S]*00:00[\s\S]*01:00/);
    await limits.click();
    await page.getByRole("button", {name:"Вернуть 104 см"}).click();
    await updated.locator(".carrier-replan-outcome-value strong").getByText("8 т", {exact:true}).waitFor();
    const depth = page.getByLabel("Глубина, см", {exact:true});
    await depth.fill("165");
    const forecastRequest = responseFor(page, "/carrier/preview");
    await page.getByRole("button", {name:"Проверить глубину"}).click();
    const forecast = (await finishRequest(forecastRequest, "Прогноз")).after.trips.find(t => t.path_id === "yana-shared-voyage");
    await limits.click();
    const basis = page.locator(".carrier-replan-limit").filter({hasText:"Совместный учебный рейс"})
      .getByRole("group", {name:"Ограничение по глубине"});
    await basis.getByText(/Прогноз глубины · 135,2 см/).waitFor();
    assert.match(await basis.innerText(), /Опорный промер · 165 см/);
    const release = forecast.leg_limits[forecast.limiting_depth_index];
    await basis.getByText(/Выпуск прогноза доступен с/).locator(`time[datetime="${release.known_at}"]`).waitFor();
    assert.equal(await basis.getByRole("link").getAttribute("href"), release.source_ref);
    await limits.click();
    await depth.fill("104");
    await page.getByRole("button", {name:"Проверить глубину"}).click();
    await updated.locator(".carrier-replan-outcome-value strong").getByText("8 т", {exact:true}).waitFor();
    const execution = page.getByRole("region", {name:"Исполнение партии"});
    const selectedLot = execution.getByRole("combobox", {name:"Партия"});
    await selectedLot.selectOption("yana-municipal-equipment-lot-v1");
    await page.getByRole("button",{name:"Лента и первый сигнал"}).click();
    await page.getByRole("heading",{name:"Лента 17–24 сентября"}).waitFor();
    const days = page.locator(".diagnostics-days");
    assert.equal(await days.locator("> li").count(), 8);
    assert.equal(await days.locator('> li').filter({hasText:"Первый сигнал риска"}).locator("button time").getAttribute("datetime"), "2026-09-21T00:00:00Z");
    assert.ok(await days.locator('time[datetime="2026-09-22T00:00:00Z"]').count() >= 2);
    assert.equal(await selectedLot.inputValue(), "yana-municipal-equipment-lot-v1");
    assert.equal(new URL(page.url()).searchParams.get("scenario"), example.scenario_id);
    await page.getByRole("button",{name:"Перейти к перепланированию"}).click();
    await auth(page);
    await page.getByText("Добавить учебный промер",{exact:true}).click();
    const eventReq = responseFor(page, "/carrier/events");
    const jobReq = responseFor(page, "/carrier/jobs");
    await page.getByRole("button",{name:"Записать промер и рассчитать"}).click();
    const sounding = await finishRequest(eventReq, "Промер");
    const job = await finishRequest(jobReq, "Очередь Яны");
    assert.equal(sounding.depth_cm, example.depth_cm);
    assert.equal(sounding.schema_version, 2);
    assert.ok(Date.parse(sounding.validity.end) > Date.parse(sounding.known_at));
    assert.equal(sounding.known_at, example.as_of);
    await page.getByRole("heading",{name:"Подтвердить вариант"}).waitFor();
    const result = page.locator(".carrier-replan-results");
    await result.getByText(rubles.format(example.plan.direct_cost_rub) + " ₽", {exact:true}).first().waitFor({state:"attached"});
    await result.getByText(rubles.format(example.plan.total_cost_rub) + " ₽", {exact:true}).first().waitFor();
    await result.getByText("Источники и ограничения по участкам", {exact:true}).click();
    const reserveLimit = result.locator(".carrier-replan-limit").filter({hasText:"Учебное резервное судно · малый трюм"});
    await reserveLimit.getByText("Предел пути по массе 4,5 т", {exact:false}).first().waitFor();
    await result.getByText(/Предел пути по массе указан до учёта грузового объёма/).waitFor();
    await reserveLimit.getByText(/для порожнего судна · 0 т/).waitFor();
    await reserveLimit.getByText(/требуется 90 см · запас к порогу 14 см/).waitFor();
    const assignedReserve = result.locator(".carrier-replan-party").filter({has:page.locator("header strong", {hasText:"Учебное резервное судно · малый трюм"})});
    await assignedReserve.getByText("Ограничения для этой загрузки",{exact:true}).click();
    await assignedReserve.getByText("4 т / 8 м³", {exact:true}).waitFor();
    await assignedReserve.getByText(/При загрузке 4 т · осадка 92 см/).waitFor();
    await assignedReserve.getByText(/требуется 102 см · запас к порогу 2 см/).waitFor();
    await result.getByText("Затраты и сравнение политик", {exact:true}).click();
    const effect = result.getByRole("region", {name:"Эффект перепланирования"});
    await effect.getByText(/Учебное резервное судно · малый трюм/).waitFor();
    for (const price of [101000, 169000, 68000, 1620000, 420000, 1200000, 1132000]) {
      assert.ok((await effect.innerText()).includes(rubles.format(price) + " ₽"), String(price));
    }
    await capture(page, "yana-104", effect);
    assert.equal(await result.getByText(/вес 33,3+\s*%/).count(), 3);
    await result.getByRole("heading", {name:"Цена при одинаковом объёме · 8 т"}).waitFor();
    assert.equal(await result.getByText(/вес 100\s*%/).count(), 0);
    await page.getByLabel("Причина решения").fill("Сохранить критическую партию");
    const decisionReq = responseFor(page, "/carrier/decisions");
    await page.getByRole("button",{name:"Подтвердить и забронировать"}).click();
    const decision = await finishRequest(decisionReq, "Подтверждение Яны");
    assert.equal(decision.as_of, example.as_of);
    assert.equal(decision.snapshot_id, job.snapshot_id);
    assert.equal(decision.planning_run_id, job.id);
    assert.equal(decision.scenario_id, example.scenario_id);
    assert.equal(decision.origin_class, example.origin_class);
    for (const [field, expected] of Object.entries(example.plan)) {
      assert.equal(decision.plan[field], expected, "Сохранённое решение: " + field);
    }
    assert.deepEqual([...new Set(decision.plan.scenario_costs.map(s => s.weather_release_id))], [example.weather_release_id]);
    await page.getByRole("heading",{name:"Конечная приёмка"}).waitFor();
    const acceptance = page.getByRole("region", {name:"Конечная приёмка"});
    await acceptance.getByText("В сохранённом решении для выбранной партии нет назначенного объёма.").waitFor();
    assert.equal(await acceptance.getByRole("button", {name:"Записать приёмку"}).count(), 0);
    await selectedLot.selectOption(receipt.lot_id);
    await accept(page, acceptance, receipt, "Браузерный прогон · акт № 1");
    await closeEnough(page, receipt.accepted_kg / 1000, receipt.remaining_kg / 1000);
    await page.getByRole("button",{name:"К обзору исполнения"}).click();
    const soundingSummary = page.getByText(/^Учебный промер диспетчера · 104 см · доступен с/);
    await soundingSummary.click();
    await soundingSummary.locator("..").getByText(sounding.source_ref, {exact:true}).waitFor();
    await closeEnough(page, receipt.accepted_kg / 1000, receipt.remaining_kg / 1000);
    await page.getByRole("button",{name:"Открыть сохранённое решение"}).click();
    await page.waitForURL(/decision_id=/);
    const bookmarked = page.url();
    await page.reload();
    await page.getByText("Сохранить критическую партию", {exact:false}).first().waitFor();
    await acceptance.getByText("Браузерный прогон · акт № 1", {exact:true}).waitFor();
    await closeEnough(page, receipt.accepted_kg / 1000, receipt.remaining_kg / 1000);
    assert.equal(new URL(bookmarked).searchParams.get("decision_id"), decision.id);
    const secondReceipt = {
      ...receipt, occurred_at: "2026-09-24T06:15:00Z", published_at: "2026-09-24T06:18:00Z", known_at: "2026-09-24T06:20:00Z",
    };
    await accept(page, acceptance, secondReceipt, "Браузерный прогон · акт № 2");
    await closeEnough(page, 4, 4);
    await page.getByRole("button",{name:"Вернуться к срезу решения"}).click();
    await closeEnough(page, 0, (receipt.accepted_kg + receipt.remaining_kg) / 1000);
    await page.getByRole("button",{name:"Лента и первый сигнал"}).click();
    await soundingSummary.waitFor();
    assert.equal(new URL(page.url()).searchParams.get("lot"), receipt.lot_id);
    await page.getByRole("navigation", {name:"Основная навигация"}).getByRole("button",{name:"Ещё", exact:true}).click();
    const readHistory = page.waitForResponse(response => new URL(response.url()).pathname.endsWith("/evaluation"));
    await page.getByRole("button",{name:"Исторический исход",exact:true}).click();
    const historical = await readHistory;
    assert.equal(new URL(historical.url()).searchParams.get("snapshot_id"), decision.snapshot_id);
    const outcomes = await historical.json();
    assert.equal(outcomes.snapshot_id, decision.snapshot_id);
    const lateDepth = outcomes.hydro_validation.find(row => row.target_date === "2026-09-25");
    assert.equal(lateDepth.actual_depth_cm, 105);
    assert.ok(Date.parse(lateDepth.actual_available_at) > Date.parse(example.as_of));
    await page.getByRole("region",{name:"Проверка прогноза по горизонтам"}).getByRole("row")
      .filter({has:page.locator('time[datetime="2026-09-25"]')}).getByRole("cell", {name:/^105/}).waitFor();
    const aviation = page.getByRole("region",{name:"Исторический исход"}).locator(".evidence-item", {
      hasText:"Овощи доставлены двумя рейсами из Якутска",
    });
    await aviation.getByText("11 · т", {exact:true}).waitFor();
    await page.getByRole("region",{name:"Сводки после среза"}).getByText(rubles.format(148860) + " т",{exact:true}).waitFor();
    await closeEnough(page, 0, (receipt.accepted_kg + receipt.remaining_kg) / 1000);
    const joint = page.getByRole("region", {name:"Сохранённое сравнение общего рейса"});
    const baseline = joint.getByRole("heading", {name:"Продолжение утверждённых назначений"}).locator("..");
    await baseline.getByText("4 т", {exact:true}).waitFor();
    const chosen = joint.getByRole("heading", {name:"Выбранный план"}).locator("..");
    await chosen.getByText("8 т", {exact:true}).waitFor();
    await chosen.getByText(rubles.format(example.plan.direct_cost_rub) + " ₽", {exact:true}).waitFor();
    await chosen.getByText(rubles.format(example.plan.total_cost_rub) + " ₽", {exact:true}).waitFor();
    await chosen.getByText("Нет данных", {exact:true}).waitFor();
    await page.getByText("Расчёт рейсов одной партии · Продовольствие", {exact:true}).waitFor();

    const withoutInvoice = await costReport(page, joint);
    assert.equal(withoutInvoice.confirmed_cost_rub, null);
    assert.deepEqual(withoutInvoice.documents, []);
    assert.equal(withoutInvoice.snapshot_id, decision.snapshot_id);
    assert.equal(withoutInvoice.as_of, decision.as_of);
    const snapshotOnly = new URL(page.url());
    snapshotOnly.searchParams.delete("run_id");
    snapshotOnly.searchParams.delete("decision_id");
    const apiWrites = [];
    function recordWrite(request) {
      if (request.method() === "POST") apiWrites.push(new URL(request.url()).pathname);
    }
    page.on("request", recordWrite);
    const readStored = page.waitForResponse(response => new URL(response.url()).pathname.endsWith(`/snapshots/${decision.snapshot_id}/planning-run`));
    await page.goto(snapshotOnly.href);
    const savedReplay = await readStored;
    assert.equal(savedReplay.request().method(), "GET");
    assert.equal((await savedReplay.json()).run.id, decision.planning_run_id);
    await chosen.getByText(rubles.format(example.plan.total_cost_rub) + " ₽", {exact:true}).waitFor();
    assert.deepEqual(apiWrites, []);
    page.off("request", recordWrite);
    const expenseUrl = `/api/v1/carrier/decisions/${decision.id}/confirmed-costs`;
    const invoice = {
      document_id: "test-carrier:invoice-01", amount_rub: 176000, source_ref: "Тестовый реестр платежей",
      paid_at: "2026-09-26T01:00:00Z", known_at: "2026-09-27T00:00:00Z",
    };
    await page.route(url => url.pathname === expenseUrl, route => {
      const url = new URL(route.request().url());
      assert.equal(url.searchParams.get("outcome_revision"), outcomes.outcome_revision);
      return route.fulfill({ json: {
        decision_id: decision.id, outcome_revision: outcomes.outcome_revision, confirmed_cost_rub: invoice.amount_rub,
        documents: [invoice],
      }});
    });
    snapshotOnly.searchParams.set("outcome_revision", outcomes.outcome_revision);
    await page.goto(snapshotOnly.href);
    await chosen.getByText(rubles.format(invoice.amount_rub) + " ₽", {exact:true}).waitFor();
    await chosen.getByText(rubles.format(example.plan.total_cost_rub) + " ₽", {exact:true}).waitFor();
    await joint.getByText("Документы об оплате", {exact:true}).click();
    await joint.getByText(invoice.document_id, {exact:true}).waitFor();
    await joint.getByText(invoice.source_ref, {exact:true}).waitFor();
    const paid = await costReport(page, joint);
    assert.equal(paid.confirmed_cost_rub, invoice.amount_rub);
    assert.deepEqual(paid.documents, [invoice]);
    await joint.locator(`time[datetime="${invoice.known_at}"]`).waitFor();
    console.log("Яна: 104 см · 169 000 / 589 000 ₽ · 2 т / 6 т на расчёте и обзоре · reload решения с актом");
    const mobile = await browser.newContext({viewport:{width:390,height:844}, isMobile:true, deviceScaleFactor:1, serviceWorkers:"block"});
    await mobile.route(url => url.origin !== base, route => route.abort());
    const viewport = await mobile.newPage();
    viewport.on("pageerror", error => errors.push(error.message));
    await viewport.goto(base + "/?scenario=demo-indigirka-coal-v1");
    await viewport.getByRole("button", {name:"Сводка", exact:true}).click();
    await viewport.getByRole("button",{name:"Перепланировать общий рейс"}).click();
    assert.match(await viewport.locator(".carrier-replan-territory").innerText(), /Индигирка.*Белая Гора/);
    await viewport.getByRole("button",{name:"Лента и первый сигнал"}).click();
    await viewport.getByRole("heading",{name:"Лента 17–24 сентября"}).waitFor();
    await viewport.getByRole("button",{name:"Перейти к перепланированию"}).click();
    await auth(viewport);
    const indJob = responseFor(viewport, "/carrier/jobs");
    await viewport.getByRole("button",{name:"Рассчитать по доступным данным"}).click();
    const queued = await finishRequest(indJob, "Очередь Индигирки");
    assert.ok(queued.id);
    await viewport.getByRole("heading",{name:"Результат перепланирования"}).waitFor();
    await viewport.getByText("Источники и ограничения по участкам", {exact:true}).click();
    await viewport.getByText("Нет промера или разрешённой глубины из паспорта плеча на этот период", {exact:true}).first().waitFor();
    const compactLimit = viewport.locator(".carrier-replan-limit").filter({hasText:"Малый трюм"});
    await compactLimit.getByText("Предел пути по массе 45 т", {exact:false}).first().waitFor();
    await compactLimit.getByText(/для порожнего судна · 0 т/).waitFor();
    const indUrl = new URL(viewport.url());
    assert.equal(indUrl.searchParams.get("snapshot_id"), queued.snapshot_id);
    assert.equal(indUrl.searchParams.get("run_id"), queued.id);
    assert.equal(indUrl.searchParams.get("scenario"), "demo-indigirka-coal-v1");
    const bodyWidth = await viewport.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
    assert.ok(bodyWidth[0] <= bodyWidth[1], "На мобильном горизонтальная прокрутка " + bodyWidth);
    await viewport.getByRole("combobox",{name:"Политика",exact:true}).selectOption("total_cost");
    await viewport.getByLabel("Причина решения").fill("Сентябрьская доставка угля");
    const indDecisionRequest = responseFor(viewport, "/carrier/decisions");
    await viewport.getByRole("button", {name:"Подтвердить и забронировать"}).click();
    const indDecision = await finishRequest(indDecisionRequest, "Подтверждение Индигирки");
    assert.equal(indDecision.strategy, "total_cost");
    assert.deepEqual([indDecision.plan.delivered_kg, indDecision.plan.total_cost_rub], [90000, 300000]);
    await viewport.waitForURL(/decision_id=/);
    const lateDecision = new URL(viewport.url());
    lateDecision.searchParams.set("as_of", "2026-09-26T14:00:00Z");
    lateDecision.searchParams.set("live", "1");
    await viewport.goto(lateDecision.href);
    const coalForm = viewport.getByRole("region", {name:"Конечная приёмка"});
    await coalForm.getByText(/можно принять 80 т/).waitFor();
    assert.equal(await coalForm.getByLabel("Принято, кг").getAttribute("max"), "80000");
    const coalReceipt = {lot_id:"demo-coal-lot", accepted_kg:2000, occurred_at:"2026-09-26T14:00:00Z",
      published_at:"2026-09-26T14:00:00Z", known_at:"2026-09-26T14:00:00Z"};
    await accept(viewport, coalForm, coalReceipt, "Контроль угля · 2 т");
    await coalForm.getByText(/можно принять 78 т/).waitFor();
    assert.equal(await coalForm.getByLabel("Принято, кг").getAttribute("max"), "78000");
    await closeEnough(viewport, 42, 78);
    await viewport.reload();
    await coalForm.getByText(/можно принять 78 т/).waitFor();
    assert.equal(await viewport.getByRole("combobox",{name:"Политика",exact:true}).inputValue(), "total_cost");
    lateDecision.searchParams.set("as_of", "2026-09-26T14:10:00Z");
    await viewport.goto(lateDecision.href);
    await coalForm.getByText(/можно принять 78 т/).waitFor();
    const concurrentTime = "2026-09-26T14:05:00Z";
    const external = await viewport.request.post(base + "/api/v1/carrier/execution-events", {
      headers:{Authorization:"Bearer " + token},
      data:{...coalReceipt, decision_id:indDecision.id, accepted_kg:1000, occurred_at:concurrentTime,
        published_at:concurrentTime, known_at:concurrentTime, source_ref:"Параллельная приёмка угля"},
    });
    assert.equal(external.status(), 200);
    await coalForm.getByLabel("Принято, кг").fill("78000");
    await coalForm.getByLabel("Источник или номер акта").fill("Проверка конкурирующей записи");
    const refused = responseFor(viewport, "/carrier/execution-events");
    await coalForm.getByRole("button",{name:"Записать приёмку"}).click();
    assert.equal((await refused).status(), 409);
    await coalForm.getByText(/можно принять 77 т/).waitFor();
    assert.equal(await coalForm.getByLabel("Принято, кг").inputValue(), "78000");
    await closeEnough(viewport, 43, 77);
    await viewport.goto(base + "/?section=carrier&scenario=demo-indigirka-coal-v1");
    await viewport.getByRole("button",{name:"Рассчитать по доступным данным"}).click();
    const retained = viewport.locator("summary").filter({hasText:"Рейсы и партии"});
    await retained.getByText("Сохранённые: 2", {exact:true}).waitFor();
    assert.equal(await viewport.getByText("Бронь подтверждённого рейса сохранена",{exact:true}).count(), 2);
    await viewport.getByText("Добавить учебный промер", {exact:true}).click();
    const indObservation = indSounding.observation;
    await viewport.getByRole("combobox", {name:"Участок", exact:true}).selectOption(indObservation.segment);
    await viewport.getByLabel("Новая глубина, см").fill(String(indObservation.depth_cm));
    await viewport.getByLabel("Время промера, UTC").fill(indObservation.observed_at.slice(0, 16));
    await viewport.getByLabel("Опубликовано, UTC").fill(indObservation.published_at.slice(0, 16));
    await viewport.getByLabel("Доступно с, UTC").fill(indObservation.known_at.slice(0, 16));
    await viewport.getByLabel("Действует с, UTC").fill(indObservation.validity.start.slice(0, 16));
    await viewport.getByLabel("Действует до, UTC").fill(indObservation.validity.end.slice(0, 16));
    await viewport.getByLabel("Источник промера").fill(indObservation.source_ref);
    const indEvent = responseFor(viewport, "/carrier/events");
    const indNewJob = responseFor(viewport, "/carrier/jobs");
    await viewport.getByRole("button", {name:"Записать промер и рассчитать"}).click();
    const registered = await finishRequest(indEvent, "Ручной промер Индигирки");
    const recalculated = await finishRequest(indNewJob, "Пересчёт Индигирки по промеру");
    assert.equal(registered.schema_version, 2);
    assert.equal(registered.segment, indObservation.segment);
    assert.deepEqual(registered.validity, indObservation.validity);
    assert.notEqual(recalculated.snapshot_id, queued.snapshot_id);
    await viewport.getByRole("heading", {name:"Подтвердить вариант"}).waitFor();
    await viewport.getByRole("button", {name:"Лента и первый сигнал"}).click();
    const indSummary = viewport.getByText(/^Учебный промер диспетчера · 175 см · доступен с/);
    await indSummary.click();
    await indSummary.locator("..").getByText(indObservation.source_ref, {exact:true}).waitFor();
    await indSummary.locator("..").locator(`time[datetime="${indObservation.validity.end}"]`).waitFor();
    console.log("Индигирка: исходный расчёт и ручной промер запасной протоки · действующий период и источник · 390 px");
    const iceHistory = new URL(base);
    iceHistory.search = new URLSearchParams({section:"history", scenario:"demo-indigirka-coal-v1", point:"chokurdakh", cargo:"coal"});
    for (const [cutoff, published] of [
      ["2026-09-22T00:00:00Z", false],
      ["2026-10-09T02:31:50Z", false],
      ["2026-10-09T02:31:51Z", true],
    ]) {
      iceHistory.searchParams.set("as_of", cutoff);
      await viewport.goto(iceHistory.href);
      const ice = viewport.getByRole("region", {name:"Лёд · Чокурдах"});
      await ice.getByText("08–10.10", {exact:true}).waitFor();
      assert.match(await ice.innerText(), /только пост Чокурдах/);
      if (published) {
        await ice.getByText(/О явлении сообщили внутри прогнозного окна/).waitFor();
        assert.match(await ice.innerText(), /Точное время появления льда неизвестно/);
        assert.equal(await ice.locator('time[datetime="2026-10-09T02:31:51Z"]').count(), 1);
      } else {
        await ice.getByText(/сообщения о наблюдении ещё нет/).waitFor();
        assert.equal(await ice.getByRole("link", {name:"Оригинал обзора"}).count(), 0);
      }
    }
    console.log("Чокурдах: сентябрьский прогноз, срез за секунду до RSS и появление обзора в 02:31:51 UTC");
    await checkLimitingDocument(page);
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
