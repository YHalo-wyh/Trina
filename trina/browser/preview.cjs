// 只接收内置工具传入的文档内容，不接受导航地址或用户脚本。
"use strict";
const fs = require("node:fs");
const { chromium } = require(process.argv[2]);

async function preview() {
  const { html, width, height, action, output } = JSON.parse(fs.readFileSync(0, "utf8"));
  const browser = await chromium.launch({ headless: true });
  try {
    const context = await browser.newContext({
      javaScriptEnabled: false, offline: true, serviceWorkers: "block",
      acceptDownloads: false, viewport: { width, height }
    });
    const origin = "https://preview.invalid/";
    let served = false;
    await context.route("**/*", route => {
      if (served || route.request().url() !== origin) return route.abort();
      served = true;
      return route.fulfill({
        contentType: "text/html; charset=utf-8",
        headers: {
          "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; form-action 'none'; sandbox",
          "X-DNS-Prefetch-Control": "off"
        },
        body: html
      });
    });
    const page = await context.newPage();
    page.setDefaultTimeout(10000);
    await page.goto(origin, { waitUntil: "load" });
    const result = { title: (await page.title()).slice(0, 240), width, height };
    if (action !== "screenshot") {
      const text = await page.locator("body").innerText();
      result.text = text.slice(0, 6000);
      result.truncated = text.length > 6000;
    }
    if (action !== "snapshot") {
      await page.screenshot({ path: output, type: "png", animations: "disabled" });
    }
    // Windows 的本地代码页不一定是 UTF-8，回执保持 ASCII。
    process.stdout.write(JSON.stringify(result).replace(/[^\x00-\x7f]/g,
      ch => "\\u" + ch.charCodeAt(0).toString(16).padStart(4, "0")));
  } finally {
    await browser.close();
  }
}
preview().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
