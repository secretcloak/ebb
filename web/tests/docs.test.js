// Reads the documentation in a real browser: every link, the search, and a phone.
//
// EBB_SITE is the built site with docs/ in it, from web/docs/build.py.
import assert from "node:assert/strict";
import { readFile, readdir } from "node:fs/promises";
import { createServer } from "node:http";
import { extname, join, normalize } from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const site = process.env.EBB_SITE ?? fileURLToPath(new URL("../../build-wasm/web/site", import.meta.url));
const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".json": "application/json", ".pdf": "application/pdf" };

let server;
let browser;
let address;

before(async () => {
  server = createServer(async (request, response) => {
    const path = normalize(decodeURI(new URL(request.url, "http://local").pathname));
    try {
      const body = await readFile(join(site, path.endsWith("/") ? `${path}index.html` : path));
      response.writeHead(200, { "content-type": types[extname(path)] ?? (path.endsWith("/") ? "text/html" : "application/octet-stream") }).end(body);
    } catch {
      response.writeHead(404).end();
    }
  });
  await new Promise((ready) => server.listen(0, "127.0.0.1", ready));
  address = `http://127.0.0.1:${server.address().port}/docs/`;
  browser = await chromium.launch({ executablePath: process.env.EBB_BROWSER });
});

after(async () => {
  await browser?.close();
  server?.close();
});

async function open(path, options) {
  const context = await browser.newContext(options);
  const page = await context.newPage();
  const problems = [];
  page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
  page.on("pageerror", (error) => problems.push(String(error)));
  await page.goto(address + path);
  return { page, problems, close: () => context.close() };
}

test("every link, picture and anchor of every page exists, also on a phone", async () => {
  const pages = (await readdir(join(site, "docs"))).filter((name) => name.endsWith(".html"));
  assert.ok(pages.length > 20);
  const answers = new Map();
  const { page, problems, close } = await open("", { viewport: { width: 360, height: 740 }, isMobile: true });
  for (const name of pages) {
    await page.goto(address + name);
    const seen = await page.evaluate(() => ({
      links: [...document.querySelectorAll("a[href], img[src]")].map((link) => link.href || link.src),
      wide: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      titles: document.querySelectorAll("h1").length,
    }));
    assert.equal(seen.titles, 1, name);
    assert.ok(seen.wide <= 0, `${name} is ${seen.wide} pixels wider than a phone`);
    for (const link of seen.links.filter((to) => to.startsWith(address))) {
      const [to, anchor] = link.split("#");
      if (!answers.has(to)) {
        const answer = await page.request.get(to);
        answers.set(to, answer.ok() ? await answer.text() : null);
      }
      assert.notEqual(answers.get(to), null, `${name} leads to ${link}`);
      if (anchor) assert.ok(answers.get(to).includes(`id="${anchor}"`), `${name} leads to ${link}`);
    }
  }
  assert.deepEqual(problems, []);
  await close();
});

test("the search finds a part of a page and goes there", async () => {
  const { page, problems, close } = await open("rivals.html", { viewport: { width: 1280, height: 860 } });
  await page.keyboard.press("/");
  await page.keyboard.type("stuck meter dead");
  const first = page.locator("#found a").first();
  assert.equal(await first.textContent(), "Failure drills: What the drills found");
  assert.equal(await page.locator("#pages").isVisible(), false);
  await page.keyboard.press("Enter");
  await page.waitForURL(/drills\.html#what-the-drills-found$/);
  await page.fill("#search", "zebra");
  await page.getByText("Nothing has all of these words").waitFor();
  assert.deepEqual(problems, []);
  await close();
});

test("the menu opens on a phone", async () => {
  const { page, close } = await open("index.html", { viewport: { width: 360, height: 740 }, isMobile: true, hasTouch: true, colorScheme: "dark" });
  const link = page.getByRole("link", { name: "Failure drills" });
  assert.equal(await link.isVisible(), false);
  await page.getByRole("button", { name: "All pages" }).tap();
  await link.tap();
  await page.waitForURL(/drills\.html$/);
  await close();
});
