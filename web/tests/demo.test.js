// Plays the demo in a real browser, on a laptop and on a phone.
//
// EBB_SITE is the built site. EBB_BROWSER can name an installed browser to use.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { extname, join, normalize } from "node:path";
import { after, before, describe, test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import { check } from "../../checker/check.js";
import { loadSeals } from "../../checker/seal.js";

const site = process.env.EBB_SITE ?? fileURLToPath(new URL("../../build-wasm/web/site", import.meta.url));
const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".wasm": "application/wasm", ".svg": "image/svg+xml", ".woff2": "font/woff2" };
const laptop = { viewport: { width: 1280, height: 860 } };
const phone = { viewport: { width: 360, height: 740 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true, colorScheme: "dark" };

let server;
let browser;
let address;
let slowly = false; // Holds back the second half of the traffic recording.

before(async () => {
  server = createServer(async (request, response) => {
    const path = normalize(new URL(request.url, "http://local").pathname);
    try {
      const body = await readFile(join(site, path === "/" ? "index.html" : path));
      response.writeHead(200, { "content-type": types[extname(path)] ?? (path === "/" ? "text/html" : "application/octet-stream") });
      if (slowly && path.endsWith(".ebbr")) {
        response.write(body.subarray(0, body.length / 2));
        while (slowly) await sleep(20);
        response.end(body.subarray(body.length / 2));
      } else {
        response.end(body);
      }
    } catch {
      response.writeHead(404).end();
    }
  });
  await new Promise((ready) => server.listen(0, "127.0.0.1", ready));
  address = `http://127.0.0.1:${server.address().port}/`;
  browser = await chromium.launch({ executablePath: process.env.EBB_BROWSER });
});

after(async () => {
  await browser?.close();
  server?.close();
});

async function open(options) {
  const context = await browser.newContext(options);
  const page = await context.newPage();
  const problems = [];
  page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
  page.on("pageerror", (error) => problems.push(String(error)));
  await page.goto(address);
  await page.waitForSelector("#emergency:not(:disabled)", { timeout: 60_000 });
  await page.selectOption("#speed", "300");
  return {
    page,
    log: () => page.locator("#log").innerText(),
    verdict: async () => {
      await page.waitForSelector("#verdict:not([hidden])", { timeout: 120_000 });
      return page.locator("#verdict").innerText();
    },
    done: async () => {
      assert.deepEqual(problems, []);
      await context.close();
    },
  };
}

describe("the demo", { concurrency: true }, () => {
  for (const [name, options] of Object.entries({ laptop, phone })) {
    test(`a quarter less power is kept, even when a rack fails: ${name}`, async () => {
      const { page, log, verdict, done } = await open(options);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      await page.click("#emergency");
      await page.waitForFunction(() => document.querySelector("#log").innerText.includes("at the target"), null, { timeout: 60_000 });
      await page.click("#break");
      assert.match(await verdict(), /^Promise kept\. Power fell to \d+ kW in \d+ seconds/);
      assert.match(await log(), /Rack 1 failed/);
      await page.click("#repair");
      await done();
    });
  }

  test("a visitor cannot forge the receipt, and can save the real one", async () => {
    const { page, verdict, done } = await open({ ...laptop, acceptDownloads: true });
    await page.click("#emergency");
    assert.match(await verdict(), /^Promise kept/);
    const answer = (text) => page.waitForSelector(`#receipt .answer:has-text("${text}")`);
    await answer("Genuine. 182 signatures and the ledger add up, and the promise was kept.");
    for (const [cheat, problem] of Object.entries({
      lower: "Refused: reading number 90 does not match its signature.",
      delete: "Refused: a reading is missing or out of order after number 89.",
      promise: "Refused: the grid operator called on a different promise.",
    })) {
      await page.click(`[data-cheat=${cheat}]`);
      await answer(problem);
    }
    await page.click("[data-cheat=none]");
    await answer("Genuine.");
    const [download] = await Promise.all([page.waitForEvent("download"), page.click("[data-part=save]")]);
    const command = await page.locator("[data-part=command]").innerText();
    const receipt = JSON.parse(await readFile(await download.path(), "utf8"));
    const result = await check(receipt, command.split(" ").at(-1));
    assert.deepEqual([result.genuine, result.kept, result.readings], [true, true, 180]);
    await done();
  });

  test("a visitor can keep the readings secret and still prove the promise", async () => {
    const { page, verdict, done } = await open({ ...laptop, acceptDownloads: true });
    await page.click("#emergency");
    assert.match(await verdict(), /^Promise kept/);
    const answer = (text) => page.waitForSelector(`#receipt .answer:has-text("${text}")`, { timeout: 90_000 });
    await answer("Genuine.");
    await page.click("[data-part=private]");
    await answer("The 180 readings are sealed and only you can see them.");
    const statement = await page.locator("[data-part=statement]").innerText();
    assert.match(statement, /^ebb sealed 1\n(.*\n)*seal [0-9a-f]{64}\nsigned /);
    for (const [cheat, problem] of Object.entries({
      lower: "Refused: reading number 90 does not match its signature.",
      delete: "Refused: a reading is missing or out of order after number 89.",
      promise: "Refused: the grid operator called on a different promise.",
    })) {
      await page.click(`[data-cheat=${cheat}]`);
      await answer(problem);
    }
    await page.click("[data-cheat=none]");
    await answer("Genuine, and the promise was kept.");
    const [download] = await Promise.all([page.waitForEvent("download"), page.click("[data-part=save]")]);
    const command = await page.locator("[data-part=command]").innerText();
    const saved = await readFile(await download.path(), "utf8");
    assert.doesNotMatch(saved, /joules/);
    const seals = await loadSeals(await readFile(new URL("../../checker/seal.wasm", import.meta.url)));
    const result = await check(JSON.parse(saved), command.split(" ").at(-1), seals);
    assert.deepEqual([result.genuine, result.kept, result.private], [true, true, true]);
    await page.click("[data-part=private]");
    await answer("Genuine. 182 signatures");
    await done();
  });

  test("a slow connection shows how much has arrived", async () => {
    const context = await browser.newContext(laptop);
    const page = await context.newPage();
    slowly = true;
    try {
      await page.goto(address);
      await page.waitForFunction(() => /Loading recorded traffic, 0\.\d MB/.test(document.getElementById("state").textContent));
      assert.equal(await page.locator("#emergency").isDisabled(), true);
    } finally {
      slowly = false;
    }
    await page.waitForFunction(() => document.getElementById("state").textContent === "Running normally");
    await context.close();
  });

  test("a cut that is too deep is reported, not hidden", async () => {
    const { page, log, verdict, done } = await open(laptop);
    await page.selectOption("#hour", "62.5");
    await page.waitForSelector("#emergency:not(:disabled)");
    await page.selectOption("#cut", "0.4");
    await page.click("#emergency");
    assert.match(await verdict(), /^Promise not kept\..*Ebb said so during the event/);
    assert.match(await log(), /out of reach by \d+ kW/);
    await done();
  });

  for (const [name, options] of Object.entries({ laptop, phone })) {
    test(`a visitor breaks a power line, and Ebb ends the overload, on a ${name}`, async () => {
      const { page, log, verdict, done } = await open(options);
      const state = (text) => page.waitForFunction((t) => document.getElementById("grid-state").textContent.includes(t), text, { timeout: 60_000 });
      await state("Every line is within its limit");
      await page.click("#break-line");
      await state("Springfield 2 to Springfield 1 has failed. Springfield 1 to Springfield 5 carries 1");
      await state("within its limit again");
      assert.match(await page.locator("#grid-state").innerText(), /was overloaded for \d\d seconds/);
      const megawatts = async () => Number(await page.locator("#grid-megawatts").innerText());
      assert.ok((await megawatts()) < 265);
      await page.click("text=Without Ebb");
      await state("would still carry 1");
      assert.ok((await megawatts()) > 300);
      assert.match(await log(), /The grid asks for 20% less/);
      assert.match(await verdict(), /^Promise kept/);
      await state("Every line is within its limit"); // It is repaired by then.
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      await done();
    });
  }

  test("most lines can fail without anything else happening", async () => {
    const { page, log, done } = await open(laptop);
    await page.selectOption("#line", { label: "Peoria 3 to Peoria Heights" });
    await page.waitForFunction(() => document.getElementById("grid-state").textContent === "Peoria 3 to Peoria Heights has failed. The other lines can carry its power, so nothing else has to happen.");
    await page.click("#break-line"); // Repairs it.
    await page.waitForFunction(() => document.getElementById("grid-state").textContent.startsWith("Every line is within its limit"));
    assert.doesNotMatch(await log(), /The grid asks/);
    await done();
  });

  test("it survives losing half its racks, an early end and a second emergency", async () => {
    const { page, verdict, done } = await open(laptop);
    for (let i = 0; i < 5; i++) await page.click("#break");
    await page.waitForSelector("#break:disabled");
    await page.click("#emergency");
    await page.waitForFunction(() => document.querySelector("#emergency").textContent.startsWith("End"));
    await page.click("#emergency");
    assert.match(await verdict(), /ended too early/);
    await page.click("#repair");
    await page.click("#emergency");
    await page.waitForSelector("#verdict", { state: "hidden" });
    assert.match(await verdict(), /^Promise (not )?kept\./);
    await done();
  });
});
