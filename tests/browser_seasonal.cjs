const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { readFile } = require("node:fs/promises");
const { chromium } = require("playwright");

const { capture } = require("./browser_capture.cjs");
const project = process.env.COMPOSE_PROJECT_NAME;
assert.ok(project && project !== "arcticflow", "Для браузерной приёмки нужен отдельный Compose-проект");
const compose = (...args) => execFileSync("docker", ["compose", "-p", project, ...args], { encoding: "utf8" }).trim();
const base = "http://" + compose("port", "frontend", "80");
const token = compose("exec", "-T", "backend", "cat", "/var/lib/arcticflow/pilot/token");
const selector = (scenario, section, asOf) => base + "/?" + new URLSearchParams({ scenario, section, as_of: asOf });
const browser = () => chromium.launch({ channel: process.env.CHROMIUM_CHANNEL, headless: true });
const named = (page, name) => page.getByRole("button", { name, exact: true });
const outcome = page => page.locator(".carrier-replan-outcome.is-updated");
const amount = page => outcome(page).locator(".carrier-replan-outcome-value strong");
const earlyWinter = "2026-12-02T00:00:00Z";
const lateWinter = "2026-12-05T00:00:00Z";
const oct = "2026-10-03T00:00:00Z";

async function contextFor(browser, viewport) {
  const context = await browser.newContext({ viewport, serviceWorkers: "block" });
  await context.route(url => url.origin !== base, route => route.abort());
  return context;
}

function requestFor(page, path, method = "POST") {
  return page.waitForResponse(response => new URL(response.url()).pathname === "/api/v1/" + path
    && response.request().method() === method).then(async response => {
    if (!response.ok()) throw new Error(path + " HTTP " + response.status() + " " + await response.text());
    return response.json();
  });
}

async function signIn(page, name = "Открыть журнал") {
  await page.getByLabel("Ключ локального пилота").fill(token);
  await named(page, name).click();
}

async function calculate(page) {
  const jobRequest = requestFor(page, "carrier/jobs");
  await named(page, "Рассчитать по доступным данным").click();
  const job = await jobRequest;
  await page.getByRole("heading", { name: "Подтвердить вариант" }).waitFor();
  await page.waitForURL(url => url.searchParams.get("run_id") === job.id
    && url.searchParams.get("snapshot_id") === job.snapshot_id);
  return job;
}

async function book(page, policy) {
  await page.getByRole("combobox", { name: "Политика", exact: true }).selectOption(policy);
  await page.getByLabel("Причина решения").fill("Демонстрационный контроль изолированного расчёта");
  const decisionRequest = requestFor(page, "carrier/decisions");
  await named(page, "Подтвердить и забронировать").click();
  const decision = await decisionRequest;
  await page.waitForURL(url => url.searchParams.get("decision_id") === decision.id);
  return decision;
}

async function act(page, form, { label, button, kg, occurredAt, publishedAt, document }) {
  await form.getByLabel(label, { exact: true }).fill(String(kg));
  await form.getByLabel(button === "Записать прибытие" ? "Время прибытия, UTC" : "Время приёмки, UTC", { exact: true }).fill(occurredAt);
  await form.getByLabel("Опубликовано, UTC", { exact: true }).fill(publishedAt);
  assert.equal(await form.getByLabel("Доступно с, UTC", { exact: true }).count(), 0);
  await form.getByLabel("Источник или номер акта", { exact: true }).fill(document);
  const eventRequest = requestFor(page, "carrier/execution-events");
  await form.getByRole("button", { name: button, exact: true }).click();
  const event = await eventRequest;
  assert.equal(event.accepted_kg, kg);
  assert.equal(event.occurred_at, occurredAt + ":00Z");
  assert.equal(event.published_at, publishedAt + ":00Z");
  assert.equal(event.known_at, event.received_at);
  assert.equal(event.availability_basis, "server_receipt");
  assert.equal(event.source_ref, document);
  return event;
}

async function verifyLot(page, accepted, remaining) {
  const dashboard = page.getByRole("region", { name: "Исполнение партии" });
  await dashboard.locator("dl > div").filter({ has: page.getByText("Принято", { exact: true }) })
    .getByText(`${accepted} т`, { exact: true }).waitFor();
  assert.match(await dashboard.locator("dl").innerText(), new RegExp(`Принято\\s+${accepted} т\\s+Осталось\\s+${remaining} т`));
}

async function verifyWinterOverview(page, lot, asOf) {
  const summary = page.locator(".map-dashboard-panel");
  const current = summary.getByRole("region", { name: "Исполнение партии" });
  const manifest = summary.getByRole("region", { name: "Весь манифест" });
  await verifyLot(page, lot === "lot-01" ? 2 : 0, lot === "lot-01" ? 2 : 4);
  assert.equal(await current.getByRole("combobox").inputValue(), lot);
  assert.deepEqual(await current.locator("dd").allTextContents(), lot === "lot-01"
    ? ["4 т", "2 т", "2 т"] : ["4 т", "0 т", "4 т"]);
  assert.deepEqual(await manifest.locator("dd").allTextContents(), ["8 т", "2 т", "6 т"]);
  assert.equal(await summary.getByText("План к дате", { exact: true }).count(), 0);
  assert.equal(new URL(page.url()).searchParams.get("as_of"), asOf);
  await summary.getByText(/План всего манифеста при бронировании · 8 т/).waitFor();
  const booked = summary.getByText("По партии к сроку при бронировании", { exact: true }).locator("..");
  await booked.getByText("4 т", { exact: true }).waitFor();
  await capture(page, lot, manifest);
}

async function copy(page) {
  const before = new URL(page.url()).searchParams.get("scenario");
  const result = page.waitForResponse(response => response.url().endsWith("/carrier/demo-copies") && response.request().method() === "POST");
  await named(page, "Повторить на отдельном наборе").click();
  assert.ok((await result).ok(), "Копия сезонного сценария");
  await page.waitForURL(url => url.searchParams.get("scenario") !== before && url.searchParams.get("scenario")?.includes("-copy-"));
  return new URL(page.url()).searchParams.get("scenario");
}

async function mapOverview(page) {
  await page.goto(base + "/");
  const panel = page.locator(".map-dashboard-panel");
  await page.locator(".atlas-canvas").waitFor();
  assert.equal(await panel.isVisible(), false);
  const terrainFits = () => page.locator(".atlas-relief").evaluate(image => {
    const frame = image.ownerSVGElement.getBoundingClientRect();
    const rect = image.getBoundingClientRect();
    return rect.left <= frame.left && rect.right >= frame.right && rect.top <= frame.top && rect.bottom >= frame.bottom;
  });
  assert.ok(await terrainFits(), "Рельеф закрывает весь обзор");
  await page.locator(".atlas-canvas").press("ArrowLeft");
  assert.ok(await terrainFits(), "Перемещение не открывает границу рельефа");
  await page.locator(".atlas-canvas").press("Home");
  assert.ok(await page.locator(".atlas-reach").first().evaluate(line => line.points.length > 10));
  await page.locator(".atlas-risk-summary").getByText(/Мелководье/).waitFor();
  await named(page, "Сводка").click();
  await panel.getByText("Продовольствие", { exact: true }).first().waitFor();
  await named(page, "Риски").click();
  await panel.getByText(/Мелководье/).waitFor();
  await named(page, "Риски").click();
  await panel.waitFor({ state: "hidden" });
  await named(page, "Показатели").click();
  await panel.getByRole("heading", { name: "Сезон и лёд" }).waitFor();
  assert.doesNotMatch(await panel.textContent(), /Указать вероятность вручную|Вероятность появления льда|Сценарное допущение диспетчера/);
  assert.equal(await panel.locator("input").count(), 0);
  await panel.getByText("Первые плавучие формы льда", { exact: true }).first().waitFor();
  await panel.getByText(/Сайды — Усть-Куйга/).first().waitFor();
  await page.keyboard.press("Escape");
  await panel.waitFor({ state: "hidden" });
  await named(page, "Варианты").click();
  await panel.getByText("Сравнение вариантов", { exact: false }).click();
  const reserve = panel.locator(".voyage-option-card").filter({ hasText: "Малый резерв" });
  await reserve.getByText("44 000 ₽", { exact: true }).first().waitFor();
  await named(reserve, "Маршрут на карте").click();
  await panel.waitFor({ state: "hidden" });
  await page.reload();
  await page.locator(".route-panel .panel-title").getByText(/резервное судно/).waitFor();
  assert.equal(new URL(page.url()).searchParams.get("voyage"), "yana-reserve");
  assert.equal(new URL(page.url()).searchParams.has("decision_id"), false);
  const settings = page.getByRole("button", { name: /Сменить поставку и дату/ });
  const scenario = page.getByRole("combobox", { name: "Сценарий", exact: true });
  await settings.click();
  await scenario.selectOption("demo-indigirka-coal-v1");
  await page.keyboard.press("Escape");
  assert.equal(new URL(page.url()).searchParams.get("voyage"), "yana-reserve");
  await settings.click();
  assert.equal(await scenario.inputValue(), "yana-food-v2");
  await scenario.selectOption("demo-indigirka-coal-v1");
  await named(page, "Применить").click();
  await page.getByText("Чокурдах → Белая Гора", { exact: true }).first().waitFor();
  const search = page.getByLabel("Найти пункт или участок");
  await search.fill("Чок");
  await search.press("Enter");
  await page.locator(".atlas-inspector").getByRole("heading", { name: "Чокурдах" }).waitFor();
  await page.goBack();
  await page.locator(".route-panel .panel-title").getByText(/резервное судно/).waitFor();
}

async function winter(page, chromium, errors) {
  await page.goto(selector("winter-yana-v1", "dispatch", earlyWinter));
  const road = page.locator(".atlas-reach--road").first();
  await road.waitFor();
  assert.ok(await road.evaluate(line => line.points.length > 100), "Зимник проходит по трассе");
  await page.locator(".atlas-map-reach.is-risk").first().waitFor();
  const notice = page.locator(".atlas-risk-summary");
  assert.match(await notice.innerText(), /полной массы.*4 т/i);
  await notice.click();
  const risks = page.locator(".voyage-risks");
  await risks.getByText(/вторая партия · 4 т остатка/).waitFor();
  const cause = await risks.locator(".voyage-navigation-risks").innerText();
  assert.match(cause, /полной массы.*10 т.*без груза.*6 т.*4 т из 8 т.*ещё один рейс/i);
  assert.doesNotMatch(cause, /деление партии запрещено/i);
  await risks.getByRole("link", { name: /приказ № 04\/1230/ }).first().waitFor();

  await page.goto(selector("winter-yana-v1", "dispatch", lateWinter));
  await named(page, "Риски").click();
  await risks.getByRole("link", { name: /приказ № 04\/1259/ }).first().waitFor();
  assert.equal(await risks.locator(".voyage-navigation-risks").count(), 0);
  assert.equal(await notice.count(), 0);
  assert.equal(await page.locator(".atlas-map-reach.is-risk").count(), 0);
  assert.equal(await risks.getByText("Затронутые партии").count(), 0);

  await page.goto(selector("yana-food-v2", "dispatch", "2026-09-22T00:00:00Z"));
  await named(page, "Сводка").click();
  await named(page, "Сезонные сценарии").click();
  await page.getByRole("heading", { name: "Сезонные сценарии" }).waitFor();
  await page.locator(".seasonal-value").getByText("10 т", { exact: false }).waitFor();
  await page.getByRole("link", { name: "Открыть расчёт рейса" }).click();
  await page.getByRole("heading", { name: "Общий рейс по зимнику" }).waitFor();
  assert.equal(new URL(page.url()).searchParams.get("as_of"), earlyWinter);
  await amount(page).getByText("4 т", { exact: true }).waitFor();
  await signIn(page);
  const copyId = await copy(page);
  assert.match(copyId, /^winter-yana-v1-copy-/);
  await amount(page).getByText("4 т", { exact: true }).waitFor();
  await page.getByText(/приказ № 04\/1230/).first().waitFor();
  assert.equal(await page.getByText(/Эффект изменения внешних условий/).count(), 0);
  await named(page, "5 декабря").click();
  await page.getByText(/приказ № 04\/1259/).first().waitFor();
  await amount(page).getByText("8 т", { exact: true }).waitFor();
  await page.getByText("Ограничения для этой загрузки", { exact: true }).click();
  await page.getByText("Официальный предел полной массы", { exact: true }).first().waitFor();
  await page.getByText("Масса учебного состава без груза", { exact: true }).first().waitFor();
  await page.getByText("Расчётный предел полезного груза", { exact: true }).first().waitFor();
  await page.locator(".carrier-replan-party .badge.green").getByText(/Проходит по расчёту при указанных параметрах/).first().waitFor();
  await page.getByText(/Приказ подтверждает только предел полной массы/).first().waitFor();
  const order = page.getByRole("link", { name: /приказ № 04\/1259/ }).first();
  assert.match(await order.getAttribute("href"), /^https:\/\//);
  assert.equal(new URL(page.url()).searchParams.get("as_of"), lateWinter);
  const pinnedEvidence = page.waitForResponse(response => /\/carrier\/snapshots\/[^/]+\/seasonal-evidence/.test(response.url()));
  const job = await calculate(page);
  assert.ok((await pinnedEvidence).ok(), "Закреплённые зимние свидетельства");
  await page.getByText("Затраты и сравнение политик", { exact: true }).click();
  await page.getByRole("columnheader", { name: /Минимум прямых затрат/ }).first().waitFor();
  await page.getByRole("columnheader", { name: /Минимум полной стоимости/ }).first().waitFor();
  await page.getByText(/Фиксированная цена общего рейса входит в смету один раз/).waitFor();
  const conditions = page.locator("p").filter({ hasText: /Эффект изменения внешних условий/ });
  await conditions.waitFor();
  assert.match(await conditions.innerText(), /10 т → 20 т.*4 т → 8 т.*32\s000 ₽/);
  await page.getByText(/Эффект перепланирования на одном срезе · 0 ₽/).waitFor();
  assert.match(await conditions.innerText(), /2 декабря пересчитан по текущей версии сценария/);
  await capture(page, "winter-cost", conditions);
  const decision = await book(page, "total_cost");
  assert.equal(decision.planning_run_id, job.id);
  assert.equal(decision.plan.delivered_kg, 8000);
  assert.equal(decision.plan.direct_cost_rub, 32000);
  assert.equal(decision.plan.moves.length, 1);
  assert.deepEqual(decision.plan.moves[0].assignments.map(row => row.kg), [4000, 4000]);
  assert.equal(decision.plan.moves[0].draft_cm, null);
  const share = new URL(await page.getByRole("link", { name: "Постоянная ссылка на решение" }).getAttribute("href"), base);
  await page.reload();
  await page.getByRole("heading", { name: "Конечная приёмка" }).waitFor();

  const fresh = await contextFor(chromium, { width: 390, height: 844 });
  try {
    const phone = await fresh.newPage();
    phone.on("pageerror", error => errors.push(error.message));
    await phone.goto(share.href);
    await signIn(phone, "Открыть сохранённую запись");
    await phone.getByRole("heading", { name: "Конечная приёмка" }).waitFor();
    assert.equal(new URL(phone.url()).searchParams.get("decision_id"), decision.id);
    assert.ok(await phone.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  } finally {
    await fresh.close();
  }

  const section = page.getByRole("region", { name: "Конечная приёмка" });
  await verifyLot(page, 0, 4);
  await section.getByText("Зарегистрировать прибытие", { exact: true }).click();
  const arrived = await act(page, section.locator("details form"), {
    label: "Прибыло, кг", button: "Записать прибытие", kg: 4000, occurredAt: "2026-12-05T09:05",
    publishedAt: "2026-12-05T09:08", document: "Учебная отметка прибытия ЗИМА-1",
  });
  assert.equal(arrived.kind, "arrival");
  assert.equal(arrived.path_id, decision.plan.moves[0].path_id);
  await section.getByRole("list", { name: "Операции по решению" }).getByText(/Прибытие/).waitFor();
  await verifyLot(page, 0, 4);

  const receipt = {
    label: "Принято, кг", button: "Записать приёмку", kg: 2000, occurredAt: "2026-12-05T09:20",
    publishedAt: "2026-12-05T09:21", document: "Учебный акт частичной приёмки ЗИМА-2",
  };
  const finalForm = section.locator("> form");
  const first = await act(page, finalForm, receipt);
  await verifyLot(page, 2, 2);
  assert.equal(Date.parse(new URL(page.url()).searchParams.get("as_of")), Date.parse(first.known_at));
  const repeated = await act(page, finalForm, receipt);
  assert.equal(repeated.id, first.id);
  assert.equal(repeated.known_at, first.known_at);
  await named(page, "К обзору исполнения").click();
  const picker = page.getByRole("region", { name: "Исполнение партии" }).getByRole("combobox");
  await verifyWinterOverview(page, "lot-01", first.known_at);
  await picker.selectOption("lot-02");
  await verifyWinterOverview(page, "lot-02", first.known_at);
  await page.reload();
  await verifyWinterOverview(page, "lot-02", first.known_at);
  await named(page, "История и экспорт CSV").click();
  const historyDialog = page.getByRole("dialog", { name: "История и экспорт CSV" });
  await historyDialog.waitFor();
  assert.equal(await historyDialog.getByText("Весь манифест").count(), 0);
  await historyDialog.getByText(/По этой партии пока нет актов/).waitFor();
  await historyDialog.getByRole("combobox", { name: "Партия" }).selectOption("lot-01");
  await historyDialog.getByText("Принято получателем").waitFor();
  await historyDialog.getByRole("combobox", { name: "Партия" }).selectOption("lot-02");
  await verifyLot(page, 0, 4);
  const csvDownload = page.waitForEvent("download");
  await named(page, "Скачать историю CSV").click();
  const csv = await readFile(await (await csvDownload).path(), "utf8");
  assert.ok(csv.includes(first.lot_id) && csv.includes("2000") && csv.includes("Конечный акт"));
  for (const [lot, accepted, remaining] of [["lot-01", 2000, 2000], ["lot-02", 0, 4000]]) {
    for (const [field, kg] of [["Обязательство", 4000], ["Принято", accepted], ["Осталось", remaining]]) {
      assert.ok(csv.split("\r\n").some(row => row.startsWith('"' + first.known_at + '"')
        && row.includes('"' + [lot, field, kg].join('";"') + '"')), lot + " · " + field);
    }
  }
  await named(page, "Вернуться на карту").click();
  await verifyWinterOverview(page, "lot-02", first.known_at);
  await picker.selectOption("lot-01");
  await verifyWinterOverview(page, "lot-01", first.known_at);
  await named(page, "Открыть решение и акты").click();
  await verifyLot(page, 2, 2);
  const journal = section.getByRole("list", { name: "Операции по решению" });
  await journal.waitFor();
  assert.equal(await journal.getByRole("listitem").count(), 2);
  const downloadRequest = page.waitForEvent("download");
  await named(page, "Скачать решение").click();
  const exported = JSON.parse(await readFile(await (await downloadRequest).path(), "utf8"));
  assert.equal(exported.schema_version, "carrier-decision-export-v1");
  assert.equal(exported.decision.id, decision.id);
  assert.equal(exported.executions.length, 2);
  assert.ok(exported.sources.seasonal_notices.length > 0);
  assert.equal(exported.executions_as_of, first.known_at);
  assert.deepEqual(exported.assignment_balances.map(b => [b.lot_id, b.assigned_kg, b.accepted_kg, b.outstanding_kg]),
    [["lot-01", 4000, 2000, 2000], ["lot-02", 4000, 0, 4000]]);
  assert.equal(exported.modeled_effect_rub, 0);
}

async function springAndOctober(page) {
  await named(page, "Сезонные сценарии").click();
  await named(page, "Весенний ледоход").click();
  await page.locator(".seasonal-value").getByText("28.05–29.05", { exact: true }).waitFor();
  await named(page, "30 мая").click();
  await page.locator(".seasonal-value").getByText("29.05–30.05", { exact: true }).waitFor();
  await page.getByText(/Для движения нужен отдельный допуск/).waitFor();
  assert.equal(await page.getByRole("link", { name: "Открыть расчёт рейса" }).count(), 0);

  const spring = page.url();
  const checkSpring = async (tab, day, window) => {
    await tab.locator(".seasonal-value").getByText(window, { exact: true }).waitFor();
    await tab.getByText(/Юбилейное/).first().waitFor();
    await tab.locator(".seasonal-evidence .badge.amber").getByText(/Недостаточно данных/).waitFor();
    assert.equal(await named(tab, day).getAttribute("aria-pressed"), "true");
    assert.equal(await named(tab, "Весенний ледоход").getAttribute("aria-pressed"), "true");
  };
  await page.reload();
  await checkSpring(page, "30 мая", "29.05–30.05");
  await capture(page, "spring-30", page.locator(".seasonal-value"));
  await page.goBack();
  await checkSpring(page, "29 мая", "28.05–29.05");
  await page.goForward();
  await checkSpring(page, "30 мая", "29.05–30.05");
  const fresh = await contextFor(page.context().browser(), { width: 390, height: 844 });
  try {
    const tab = await fresh.newPage();
    await tab.goto(spring);
    await checkSpring(tab, "30 мая", "29.05–30.05");
    await tab.goto(base + "/?section=seasonal&episode=winter&seasonal_as_of=" + lateWinter);
    await tab.locator(".seasonal-value").getByText(/20 т/).waitFor();
    assert.equal(await named(tab, "Зимник").getAttribute("aria-pressed"), "true");
  } finally { await fresh.close(); }

  await named(page, "Осенний лёд").click();
  await page.getByText("Данных нет. К выбранному срезу выпуск ещё недоступен.").waitFor();
  await named(page, "25 сентября").click();
  await page.locator(".seasonal-value").getByText("05.10–09.10", { exact: true }).waitFor();
  await page.getByRole("link", { name: "Открыть расчёт рейса" }).click();
  await amount(page).getByText("8 т", { exact: true }).waitFor();
  await copy(page);
  await amount(page).getByText("8 т", { exact: true }).waitFor();
  await calculate(page);
  const weather = page.getByRole("region", { name: "Погода и лёд" });
  await weather.getByText(/^OCT-WX-1 ·/).waitFor();
  await weather.getByText("Сценарии льдообразования", { exact: true }).click();
  for (const horizon of [24, 48, 72]) await weather.getByRole("rowheader", { name: new RegExp(`^${horizon} ч`) }).first().waitFor();
  await page.locator(".seasonal-rule").getByText(/Поздний рейс пересекает окно и исключён/).waitFor();
  const first = await book(page, "direct_cost");
  assert.equal(first.plan.moves[0].path_id, "october-early");
  assert.equal(first.plan.direct_cost_rub, 60000);
  await page.getByRole("link", { name: "Сравнить с учебным сдвигом окна" }).click();
  await amount(page).getByText("8 т", { exact: true }).waitFor();
  await copy(page);
  await amount(page).getByText("8 т", { exact: true }).waitFor();
  await calculate(page);
  await page.locator(".seasonal-rule").getByText(/Поздний рейс проходит до начала окна/).waitFor();
  const later = await book(page, "direct_cost");
  assert.equal(later.plan.moves[0].path_id, "october-regular");
  assert.equal(later.plan.direct_cost_rub, 48000);
  assert.ok(Date.parse(later.plan.latest_start) > Date.parse(first.plan.latest_start));
  assert.equal(later.as_of, oct);
  for (const [decision, departure] of [[first, "3 окт, 16:00"], [later, "5 окт, 02:00"]]) {
    const history = new URL(selector(decision.scenario_id, "history", oct));
    history.searchParams.set("snapshot_id", decision.snapshot_id);
    history.searchParams.set("run_id", decision.planning_run_id);
    history.searchParams.set("decision_id", decision.id);
    await page.goto(history.href);
    await named(page, "Вернуться на карту").click();
    await page.locator(".route-panel .panel-title").getByText("Белая Гора → Чокурдах").waitFor();
    await named(page, "Показатели").click();
    const metrics = page.locator(".voyage-metrics");
    await metrics.getByText("Официальное окно МЧС · 05.10–09.10", { exact: true }).waitFor();
    const shift = metrics.getByText("Учебный сдвиг +2 суток · 07.10–11.10", { exact: true });
    if (decision === first) {
      assert.equal(await shift.count(), 0);
      await metrics.getByText(/Поздний рейс пересекает окно и исключён/).waitFor();
    } else {
      await shift.waitFor();
      await metrics.getByText(/Поздний рейс проходит до начала окна/).waitFor();
    }
    await capture(page, decision.plan.moves[0].path_id, metrics.locator(".seasonal-rule"));
    await metrics.getByText("Выход · " + departure + " UTC").waitFor();
    await metrics.getByText(/Индигирка, Белая Гора — Чокурдах/).first().waitFor();
    assert.equal(new URL(page.url()).searchParams.get("decision_id"), decision.id);
    await named(page, "Сводка").click();
    await page.locator(".voyage-saved").getByText(new Intl.NumberFormat("ru-RU").format(decision.plan.direct_cost_rub) + " ₽", { exact: false }).waitFor();
  }
}

async function airReserve(page) {
  await page.goto(selector("september-yana-air-v1", "carrier", "2026-09-23T23:59:59Z"));
  await page.getByRole("heading", { name: "Авиационный резерв" }).waitFor();
  await page.getByText("Данных нет. К выбранному срезу выпуск ещё недоступен.").waitFor();
  await page.getByText("Нужны данные о рейсах", { exact: true }).waitFor();
  await page.getByText("Источники и ограничения по участкам", { exact: true }).click();
  const air = page.locator(".carrier-replan-limit");
  await air.locator(".badge.amber").getByText(/Недостаточно данных/).first().waitFor();
  assert.equal(await air.locator(".badge.green").count(), 0);
  await capture(page, "air-unknown", air.first());
  await named(page, "Подтверждение доступно").click();
  await amount(page).getByText("2,5 т", { exact: true }).waitFor();
  await copy(page);
  await amount(page).getByText("2,5 т", { exact: true }).waitFor();
  await calculate(page);
  const saved = await book(page, "critical");
  assert.equal(saved.plan.delivered_kg, 2500);
  assert.equal(saved.plan.direct_cost_rub, 255000);
  assert.equal(saved.plan.moves.length, 1);
  assert.equal(saved.plan.moves[0].draft_cm, null);
  assert.equal(saved.plan.moves[0].actions.find(action => action.mode === "air").operation, "transport");
}

async function resourceUnavailable(page) {
  await page.goto(selector("winter-yana-v1", "carrier", lateWinter));
  await amount(page).getByText("8 т", { exact: true }).waitFor();
  await copy(page);
  await page.getByText("Отказ ресурса", { exact: true }).click();
  const form = page.locator("details").filter({ has: page.getByText("Отказ ресурса", { exact: true }) }).getByRole("button", { name: "Зарегистрировать отказ" });
  await form.waitFor();
  await page.getByLabel("Недоступен с, UTC", { exact: true }).fill("2026-12-05T04:00");
  await page.getByLabel("Недоступен до, UTC", { exact: true }).fill("2026-12-05T05:00");
  await page.getByLabel("Причина или документ", { exact: true }).fill("Контрольный отказ автомобиля");
  await page.getByLabel("Учебное событие в прошлом", { exact: true }).check();
  await page.getByLabel("Доступность учебного события, UTC", { exact: true }).fill("2026-12-05T00:00");
  const recorded = requestFor(page, "carrier/resource-events");
  await form.click();
  const event = await recorded;
  assert.equal(event.known_at, lateWinter);
  assert.equal(event.availability_basis, "replay_clock");
  await amount(page).getByText("0 т", { exact: true }).waitFor();
  await page.getByText("Источники и ограничения по участкам", { exact: true }).click();
  await page.getByText(/Доступность ресурса/).first().waitFor();
  const denied = page.locator(".carrier-replan-limit .badge.red").getByText(/Не проходит/).first();
  await denied.waitFor();
  await capture(page, "resource-denied", denied);
}

async function waterAndHistory(page) {
  await page.goto(selector("yana-food-v2", "forecast", "2026-09-22T00:00:00Z"));
  await page.getByRole("heading", { name: "Прогноз по участку" }).waitFor();
  await page.getByText("Качество прогноза воды на 1, 3 и 5 суток", { exact: true }).click();
  const table = page.getByRole("region", { name: /Проверка прогноза. Яна · глубина/ }).getByRole("table");
  await table.getByRole("columnheader", { name: "Покрытие нижней оценки" }).waitFor();
  const horizons = table.getByRole("rowheader");
  assert.deepEqual(await horizons.allTextContents(), ["1", "3", "5"]);
  await page.getByText("Проверка формулы глубины · архив и синтетика", { exact: true }).click();
  const real = page.getByRole("region", { name: "Архив РЕЧ-22 · сентябрь" });
  const synthetic = page.getByRole("region", { name: "Синтетический стресс-тест" });
  for (const [section, cells, correct] of [
    [real, ["9", "5", "0", "11"], "20 из 25"], [synthetic, ["43", "5", "3", "48"], "91 из 99"],
  ]) {
    await section.getByRole("table").waitFor();
    assert.deepEqual(await section.locator("tbody td").allTextContents(), cells);
    assert.ok((await section.innerText()).includes(correct));
  }
  assert.match(await real.innerText(), /30,80.+21,66.+28,55/s);
  assert.match(await real.innerText(), /2,252 см.+7,31/);
  assert.match(await synthetic.innerText(), /99 из 108.+43 из 46/s);
  await capture(page, "yana-archive", real);
  await capture(page, "yana-synthetic", synthetic);
  const depth = page.getByRole("region", { name: /Допуск по глубине · Яна/ });
  await depth.getByText(/Порог 175 см/).waitFor();
  await depth.getByText("Подробности проверки допуска", { exact: true }).click();
  const checks = depth.getByRole("table");
  assert.equal(await checks.getByRole("row").count(), 10);
  assert.deepEqual(await checks.locator("tbody tr:first-child td:last-child").allTextContents(), ["2 из 8", "5 из 14", "9 из 18"]);
  assert.deepEqual(await checks.locator("tbody tr:first-child td:nth-last-child(2)").allTextContents(), ["1 из 35", "0 из 26", "1 из 13"]);
  await capture(page, "water", checks);
  let archiveRequested = false;
  page.on("request", request => { if (new URL(request.url()).searchParams.has("retrospective")) archiveRequested = true; });
  await named(page, "Показать поздние сведения").click();
  await page.getByText("Свидетельства, опубликованные после среза", { exact: true }).waitFor();
  assert.equal(archiveRequested, false);
  await page.getByText("Гидрометеорологический архив", { exact: true }).click();
  await page.getByText(/Погода по реанализу ERA5/).waitFor();
  await page.getByText(/Наблюдения расхода · /).click();
  await page.getByText(/Среднесуточные наблюдения по бассейну/).waitFor();
  await page.getByText("Покрытие наблюдений за льдом", { exact: true }).waitFor();
  assert.equal(await page.getByText(/Ridge|Исследовательский архив расхода/i).count(), 0);
  assert.equal(archiveRequested, true);
  await page.goto(selector("demo-indigirka-coal-v1", "history", "2026-10-09T02:31:51Z"));
  await page.getByRole("region", { name: "Лёд · Чокурдах" }).getByText(/Время появления льда неизвестно|Точное время появления льда неизвестно/i).waitFor();
}

(async () => {
  const runtime = await browser();
  const errors = [];
  try {
    const context = await contextFor(runtime, { width: 1440, height: 1000 });
    const page = await context.newPage();
    page.setDefaultTimeout(20000);
    page.on("pageerror", error => errors.push(error.message));
    await mapOverview(page);
    console.log("Карта: переключение панелей, ледовые источники без ручного процента, предпросмотр, поиск и возврат по истории.");
    await winter(page, runtime, errors);
    console.log("Зимник: 4 → 8 т, одна бронь, прибытие, повтор акта, по партии 2/2 т, по манифесту 2/6 т.");
    await springAndOctober(page);
    console.log("Лёд: майские обновления доступны на своих срезах, ранний и поздний октябрьские рейсы сохранены.");
    await airReserve(page);
    console.log("Авиационный резерв: учебный допуск изменил загрузку, подтверждённый расчёт сохранён.");
    await resourceUnavailable(page);
    console.log("Отказ ресурса: доступность на момент среза исключила автомобиль на всём рейсе.");
    await waterAndHistory(page);
    console.log("Качество воды: горизонты 1/3/5 и поздние сведения открыты отдельно от метеоархива.");
    assert.deepEqual(errors, []);
  } finally {
    await runtime.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
