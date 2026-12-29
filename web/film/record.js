// Records the film about Ebb, picture by picture, so that it is smooth on any computer.
//
//   EBB_SITE=build/web/site node web/film/record.js build/film            # every scene, then ebb.mp4
//                                                                # with its words and a poster
//   EBB_SITE=build/web/site node web/film/record.js build/film cut --at 5  # one picture of one scene
//
// The demo runs on a clock of its own here, which goes on by a thirtieth of a second for each picture, or less in
// slow motion.
// Needs ffmpeg.
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import { extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const here = fileURLToPath(new URL(".", import.meta.url));
const site = process.env.EBB_SITE ?? join(here, "../../build-wasm/web/site");
const results = join(here, "../../benchmark/results/cuts");
const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".wasm": "application/wasm", ".svg": "image/svg+xml", ".woff2": "font/woff2", ".json": "application/json" };
const RATE = 30;
const AT_ONCE = Number(process.env.EBB_SCENES_AT_ONCE ?? 2);

// Put in front of the demo's worker: time only passes when the film says so.
const CLOCK = `
let filmed = 0, due = [];
performance.now = () => filmed;
self.setTimeout = (act, wait = 0) => due.push([filmed + wait, act]);
const film = new BroadcastChannel("film");
film.onmessage = ({ data }) => {
  if (data.tick === undefined) return;
  filmed += data.tick;
  const ready = due.filter(([when]) => when <= filmed + 1);
  due = due.filter(([when]) => when > filmed + 1);
  for (const [, act] of ready) act();
  postMessage({ type: "filmed" });
};
`;

const server = createServer(async (request, response) => {
  const path = normalize(new URL(request.url, "http://local").pathname);
  const file = path.startsWith("/demo/") ? join(site, path.slice(5)) : path.startsWith("/cuts/") ? join(results, path.slice(5)) : join(here, path);
  try {
    let body = await readFile(file);
    if (path === "/demo/worker.js") body = CLOCK + body;
    // Tells the film when a picture of the demo is complete.
    if (path === "/demo/main.js") body = `${body}\nhandlers.filmed = () => parent.dispatchEvent(new Event("filmed"));\n`;
    response.writeHead(200, { "content-type": types[extname(path)] ?? "application/octet-stream" }).end(body);
  } catch {
    response.writeHead(404).end();
  }
});

async function open(browser, address, name) {
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, colorScheme: "light" });
  page.on("pageerror", (error) => { throw error; });
  await page.addInitScript(() => Object.defineProperty(window, "devicePixelRatio", { value: 2 }));
  await page.goto(`${address}/film.html`);
  await page.waitForFunction(() => window.begin);
  const scene = await page.evaluate((which) => window.begin(which), name);
  const tick = (passed = 1 / RATE) =>
    page.evaluate(async (seconds) => {
      const film = (window.film ??= new BroadcastChannel("film"));
      const complete = new Promise((ready) => window.addEventListener("filmed", ready, { once: true }));
      film.postMessage({ tick: 1000 * seconds });
      await complete;
    }, passed);
  if (scene.page) {
    const demo = page.frameLocator("#demo");
    await demo.locator("#emergency:not(:disabled)").waitFor({ timeout: 60_000 });
    for (let i = 0; i < RATE; i++) await tick();
    await page.evaluate(() => window.prepare());
    for (let i = 0; i < scene.warm * RATE; i++) await tick();
  }
  return { page, scene, tick: scene.page ? tick : async () => {} };
}

async function picture({ page, tick }, t) {
  const pace = await page.evaluate((now) => window.play(now), t);
  await tick(pace / RATE);
  // The camera follows what the demo has just changed.
  await page.evaluate(async (now) => {
    window.play(now);
    await new Promise((shown) => requestAnimationFrame(() => requestAnimationFrame(shown)));
  }, t);
}

function encoder(output, input) {
  const child = spawn("ffmpeg", ["-hide_banner", "-loglevel", "error", "-y", ...input, output], { stdio: ["pipe", "inherit", "inherit"] });
  return { child, done: once(child, "close").then(([code]) => { if (code) throw new Error(`ffmpeg stopped with ${code}`); }) };
}

const [out, only, , second] = process.argv.slice(2);
await mkdir(out, { recursive: true });
server.listen(0, "127.0.0.1");
await once(server, "listening");
const address = `http://127.0.0.1:${server.address().port}`;

async function record(name) {
  const browser = await chromium.launch({ executablePath: process.env.EBB_BROWSER });
  const film = await open(browser, address, name);
  const { child, done } = encoder(join(out, `${name}.mp4`), ["-f", "image2pipe", "-framerate", String(RATE), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p"]);
  for (let i = 0; i < film.scene.seconds * RATE; i++) {
    await picture(film, i / RATE);
    if (!child.stdin.write(await film.page.screenshot({ type: "jpeg", quality: 95 }))) await once(child.stdin, "drain");
  }
  child.stdin.end();
  await done;
  await browser.close();
  console.log(`${name}: ${film.scene.seconds} seconds`);
}

async function still(name, at, file, sign = false) {
  const browser = await chromium.launch({ executablePath: process.env.EBB_BROWSER });
  const film = await open(browser, address, name);
  for (let i = 0; i / RATE <= at; i++) {
    if (film.scene.page || i / RATE > at - 1 / RATE) await picture(film, i / RATE);
  }
  await film.page.evaluate((shown) => { document.getElementById("start").toggleAttribute("hidden", !shown); }, sign);
  await film.page.screenshot({ path: join(out, file) });
  await browser.close();
}

if (second !== undefined) {
  await still(only, Number(second), `${only}-${second}.png`);
} else {
  const browser = await chromium.launch({ executablePath: process.env.EBB_BROWSER });
  const page = await browser.newPage();
  await page.goto(`${address}/film.html`);
  await page.waitForFunction(() => window.scenes);
  const names = await page.evaluate(() => Object.keys(window.scenes));
  const words = await page.evaluate(() => window.words());
  await browser.close();
  const waiting = only ? [only] : [...names];
  await Promise.all(Array.from({ length: AT_ONCE }, async () => { while (waiting.length) await record(waiting.shift()); }));
  if (!only) {
    await writeFile(join(out, "scenes.txt"), names.map((name) => `file '${name}.mp4'\n`).join(""));
    const { child, done } = encoder(join(out, "ebb.mp4"), ["-f", "concat", "-i", join(out, "scenes.txt"), "-c", "copy", "-movflags", "+faststart"]);
    child.stdin.end();
    await done;
    await writeFile(join(out, "words.txt"), `${words.join("\n")}\n`);
    await still("cut", 8, "poster.png", true);
  }
}
server.close();
