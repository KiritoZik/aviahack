const assert = require("node:assert/strict");

const labels = {
  "yana-municipal-equipment-lot-v1": "Оборудование для муниципального пункта",
  "yana-food-lot-v1": "Продовольствие",
  "lot-01": "партия 1",
  "lot-02": "партия 2",
};

function picker(page) {
  return page.getByRole("region", { name: "Исполнение партии" })
    .locator('summary[aria-label^="Партия:"]');
}

async function assertLot(page, lotId) {
  assert.ok(labels[lotId], "Неизвестная партия " + lotId);
  const trigger = picker(page);
  await trigger.waitFor();
  assert.ok((await trigger.getAttribute("aria-label")).includes(labels[lotId]), "Выбрана партия " + lotId);
}

async function chooseLot(page, lotId) {
  assert.ok(labels[lotId], "Неизвестная партия " + lotId);
  await picker(page).click();
  await page.getByRole("list", { name: "Партии поставки" })
    .getByRole("button", { name: labels[lotId] }).click();
  await page.waitForURL(url => url.searchParams.get("lot") === lotId);
  await assertLot(page, lotId);
}

module.exports = { chooseLot, assertLot };
