const { join } = require("node:path");

exports.capture = async (page, name, target) => {
  const folder = process.env.ARCTICFLOW_SCREENSHOTS;
  if (!folder) return;
  await target.evaluate(element => element.scrollIntoView({ block: "center", behavior: "instant" }));
  await page.screenshot({
    path: join(folder, name + ".png"), animations: "disabled", mask: [page.locator('input[type="password"]')],
  });
};
