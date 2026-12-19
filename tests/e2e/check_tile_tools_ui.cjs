// SPDX-License-Identifier: Apache-2.0
// Run with Playwright and Chromium installed: node tests/e2e/check_tile_tools_ui.cjs
// Set CHROME_BIN to use a local Chrome instead of Playwright's Chromium.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const assets = path.resolve(__dirname, "../../src/live_vlm_webui/static");
const raw = [
  "**Proceed slowly** <img src='https://example.invalid/track'>",
  "- Turn left\n- *Stop*",
  "```yaml\nlinear_x: 0.10\nangular_z: -0.1\n```",
  "[click](https://example.invalid) ![alt](https://example.invalid/preview)",
  "Name | Value\n---- | ----\nSpeed | 0.10",
].join("\n\n");

async function check(page) {
  const failures = [];
  page.on("pageerror", error => failures.push(error.message));
  await page.route("**/*", route => {
    failures.push(route.request().url());
    return route.abort();
  });
  page.setDefaultTimeout(5000);
  const html = fs.readFileSync(path.join(assets, "multi-camera.html"), "utf8");
  const [template] = html.match(/<template id="camera-template">.*?<\/template>/s);
  await page.setContent(`<!doctype html><body class="multi-stream-page streams-active">
    <div class="container"><div class="sidebar"></div><main class="main-content">
    <div class="camera-grid" data-count="2"></div></main></div>${template}</body>`);
  for (const file of ["webui.css", "multi-camera.css", "tile-tools.css"]) {
    await page.addStyleTag({ path: path.join(assets, file) });
  }
  for (const file of ["tile-markdown.min.js", "tile-tools.js"]) {
    await page.addScriptTag({ path: path.join(assets, file) });
  }
  await page.evaluate(initialText => {
    const template = document.getElementById("camera-template");
    window.tiles = [1, 2].map(number => {
      const card = template.content.firstElementChild.cloneNode(true);
      document.querySelector(".camera-grid").append(card);
      card.querySelector(".camera-title").textContent = "Camera " + number;
      const video = card.querySelector("video");
      const response = card.querySelector(".camera-response");
      return window.LiveVlmTileTools.attach({ number, card, video, response });
    });
    window.tiles[0].setResponse(initialText);
    // Keep the actual system clipboard and physical cameras untouched.
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: async text => { window.copied = text; } },
    });
  }, raw);

  const first = page.locator(".camera-card").first();
  const second = page.locator(".camera-card").nth(1);
  const response = first.locator(".camera-response");
  assert.equal(await response.locator("strong").innerText(), "Proceed slowly");
  assert.equal(await response.locator("li").count(), 2);
  assert.equal(await response.locator("pre code").innerText(), "linear_x: 0.10\nangular_z: -0.1");
  assert.equal(await response.locator("table").count(), 1);
  assert.equal(await page.locator(".camera-card :is(img, a, iframe, script)").count(), 0);
  await first.locator(".tile-copy").click();
  assert.equal(await page.evaluate(() => window.copied), raw);
  assert.equal(await second.locator(".tile-copy").isDisabled(), true);
  await first.locator(".tile-markdown").click();
  assert.equal(await response.textContent(), raw);
  await first.locator(".tile-markdown").click();
  assert.equal(await response.locator("strong").count(), 1);
  await first.locator(".tile-mirror").click();
  assert.equal(await first.locator("video.mirrored").count(), 1);
  assert.equal(await second.locator("video.mirrored").count(), 0);

  const fullscreen = first.locator(".tile-fullscreen");
  const overlay = first.locator(".tile-overlay");
  await fullscreen.click();
  await overlay.waitFor({ state: "visible" });
  assert(await page.evaluate(() => document.fullscreenElement === document.querySelector(".video-stage")));
  await page.evaluate(() => window.tiles[0].setResponse("**New frame**"));
  assert.equal(await overlay.locator("strong").innerText(), "New frame");
  await fullscreen.click();
  await overlay.waitFor({ state: "hidden" });
  await first.locator(".video-stage").evaluate(stage => {
    stage.requestFullscreen = () => Promise.reject(new Error("Unsupported"));
  });
  await fullscreen.click();
  await overlay.waitFor({ state: "visible" });
  await page.keyboard.press("Escape");
  await overlay.waitFor({ state: "hidden" });
  await page.evaluate(() => window.tiles[0].setResponse("Waiting for result…", false));
  assert.equal(await first.locator(".tile-copy").isDisabled(), true);

  for (const [width, height] of [[1440, 900], [1024, 768], [940, 670], [420, 800], [360, 760]]) {
    await page.setViewportSize({ width, height });
    await page.evaluate(() => {
      document.body.classList.toggle("compact-four-view", innerWidth >= 901);
      document.querySelector(".camera-grid").dataset.count = "4";
    });
    for (const selector of [".video-stage", ".description-heading"]) {
      const fits = await first.locator(selector).evaluate(el => el.scrollWidth <= el.clientWidth + 1);
      assert(fits, `${selector} overflow at ${width}px`);
    }
  }
  assert.deepEqual(failures, []);
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN });
  try {
    await check(await browser.newPage());
    console.log("Offline tile tool checks passed.");
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
