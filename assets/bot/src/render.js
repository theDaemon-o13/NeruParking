// Рендер изображений бота: node assets/bot/src/render.js  (нужен Playwright с Chromium и шрифт Inter Display)
const { chromium } = require('playwright');
const path = require('path');
(async () => {
  const b = await chromium.launch();
  for (const [name, w, h] of [['avatar', 640, 640], ['description', 640, 360]]) {
    const p = await b.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 1 });
    await p.goto('file://' + path.join(__dirname, `${name}.html`)); await p.waitForTimeout(500);
    await p.screenshot({ path: path.join(__dirname, '..', `${name}.png`) });
    await p.close();
  }
  await b.close();
})();
