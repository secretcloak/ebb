// Runs both data centers, away from the page so that it stays smooth.

const WARM_UP = 600; // Seconds simulated before the page shows anything.
const EVENT = 1800;
const READING = 10; // The meter signs the energy of this many seconds at a time.
const RESPONSE = 60; // The target must be reached within this time.
const METERING = 300; // Power is judged on averages over this long.
const RACK = 25;
const MOST_BROKEN = 5;
const SLOW_START = 60; // The first minute of an event plays slowly, because that is when it happens.
const SLOW_SPEED = 10;
const Phase = { normal: 0, event: 1, recovery: 2 };

let engine;
let lamps;
let generation = 0; // Grows with every restart, so that the page can ignore old messages.
let time = 0; // Unix time of the simulated clock.
let samples = []; // [time, watts, twin's watts or null], not sent yet.
let recent = []; // Watts of the last METERING seconds.
let event = null;
let broken = new Set();
let speed = 60;
let paused = false;
let owed = 0; // Simulated seconds that should have passed by now.
let last = 0;
let lastQuality = 0;

const mean = (values) => values.reduce((a, b) => a + b, 0) / values.length;
const log = (text) => postMessage({ type: "log", generation, time, text });
const kilowatts = (watts) => `${Math.round(watts / 1000)} kW`;

function start(hours) {
  generation += 1;
  time = engine._ebb_recording_start() + hours * 3600 - WARM_UP;
  engine._ebb_start(time);
  samples = [];
  recent = [];
  event = null;
  broken = new Set();
  owed = 0;
  postMessage({ type: "start", generation });
  for (let i = 0; i < WARM_UP; i++) second();
  log("The data center is running normally.");
}

function second() {
  const watts = engine._ebb_second();
  const twin = event ? engine._ebb_twin_second() : null;
  time += 1;
  samples.push([time, watts, twin]);
  recent.push(watts);
  if (recent.length > METERING) recent.shift();
  if (event) watch(watts);
}

function watch(watts) {
  const elapsed = time - event.start;
  if (event.over) {
    if (!event.caughtUp && engine._ebb_phase() === Phase.normal) {
      event.caughtUp = true;
      log("All waiting requests are caught up. Back to normal.");
    }
    return;
  }
  const reading = Math.floor((elapsed - 1) / READING);
  event.joules[reading] = (event.joules[reading] ?? 0) + watts;
  if (event.reached === null && watts <= event.target) {
    event.reached = elapsed;
    log(`Power is at the target after ${elapsed} seconds.`);
  }
  if (elapsed > RESPONSE) {
    event.held.push(watts);
    event.sum += watts;
    if (event.held.length > METERING) event.sum -= event.held[event.held.length - METERING - 1];
    if (event.held.length >= METERING) event.highest = Math.max(event.highest, event.sum / METERING);
  }
  const shortfall = engine._ebb_shortfall();
  if (shortfall > 3000 && elapsed > RESPONSE && !event.short) {
    event.short = true;
    log(`Ebb reports that the target is out of reach by ${kilowatts(shortfall)}. Going deeper would slow urgent requests too much.`);
  }
  if (engine._ebb_phase() !== Phase.event) finish(elapsed);
}

function finish(elapsed) {
  event.over = true;
  const minutes = Math.round(elapsed / 60);
  const judged = event.held.length >= METERING;
  const kept = judged && event.reached !== null && event.reached <= RESPONSE && event.highest <= event.target;
  const slower = engine._ebb_total(0, 0, 0.99) / engine._ebb_total(1, 0, 0.99);
  const people =
    slower < 1.02
      ? "The slowest 1% of urgent requests took no longer than without Ebb."
      : `The slowest 1% of urgent requests took ${Math.round((slower - 1) * 100)}% longer than without Ebb.`;
  let text;
  if (!judged) text = "The emergency ended too early to judge the promise.";
  else if (kept) text = `Promise kept. Power fell to ${kilowatts(event.target)} in ${event.reached} seconds and stayed there for ${minutes} minutes. ${people}`;
  else text = `Promise not kept. The target was ${kilowatts(event.target)}, and the highest five minutes averaged ${kilowatts(event.highest)}. ${event.short ? "Ebb said so during the event, instead of slowing urgent requests further. " : ""}${people}`;
  log("The grid is fine again. Ebb starts to catch up on waiting requests.");
  postMessage({ type: "verdict", generation, text, kept: judged ? kept : null });
  if (elapsed === EVENT) {
    const { start, target, usual, joules } = event;
    postMessage({ type: "evidence", generation, start, target, usual, joules });
  }
}

const actions = {
  start: ({ hours }) => start(hours),
  event: ({ cut }) => {
    const before = mean(recent);
    const target = before * (1 - cut);
    engine._ebb_start_event(target, EVENT);
    event = { start: time, end: time + EVENT, target, usual: before, joules: [], reached: null, held: [], sum: 0, highest: 0, short: false, over: false, caughtUp: false };
    log(`The grid asks for ${Math.round(cut * 100)}% less: ${kilowatts(before)} down to ${kilowatts(target)}.`);
    postMessage({ type: "event", generation, start: event.start, end: event.end, target });
  },
  end: () => {
    if (!event || event.over) return;
    engine._ebb_end_event();
    postMessage({ type: "cut short", generation, time });
    finish(time - event.start);
  },
  break: ({ rack }) => {
    const working = [...Array(10).keys()].filter((r) => !broken.has(r));
    if (broken.size >= MOST_BROKEN) return;
    const target = rack ?? working[0];
    if (broken.has(target)) return;
    broken.add(target);
    engine._ebb_break_servers(target * RACK, RACK);
    log(`Rack ${target + 1} failed. Its ${RACK * 4} GPUs are gone, and their requests start again on other servers.`);
  },
  repair: () => {
    if (broken.size === 0) return;
    broken.clear();
    engine._ebb_repair();
    log("The broken racks are repaired and starting up.");
  },
  speed: ({ value }) => (speed = value),
  pause: ({ value }) => {
    paused = value;
    owed = 0;
  },
};

function quality() {
  const both = (read) => [read(0), read(1)];
  return {
    urgentFirst: both((site) => engine._ebb_first_token(site, 0, 0.99)),
    urgentTotal: both((site) => engine._ebb_total(site, 0, 0.99)),
    standardTotal: both((site) => engine._ebb_total(site, 1, 0.99)),
  };
}

function report(now) {
  engine._ebb_lamps(lamps);
  const message = {
    type: "state",
    generation,
    time,
    samples,
    lamps: engine.HEAPU8.slice(lamps, lamps + 500),
    phase: engine._ebb_phase(),
    shortfall: engine._ebb_shortfall(),
    held: engine._ebb_held(),
    broken: broken.size,
    canBreak: broken.size < MOST_BROKEN,
    slowed: slowed(),
  };
  if (event && now - lastQuality > 250) {
    message.quality = quality();
    lastQuality = now;
  }
  samples = [];
  postMessage(message);
}

const slowed = () => event !== null && !event.over && speed > SLOW_SPEED && time - event.start < SLOW_START;

function loop() {
  const now = performance.now();
  const passed = Math.min(0.2, (now - last) / 1000);
  last = now;
  if (!paused) owed += passed * (slowed() ? SLOW_SPEED : speed);
  while (owed >= 1 && performance.now() - now < 40) {
    second();
    owed -= 1;
    if (slowed()) owed = Math.min(owed, 1);
  }
  owed = Math.min(owed, 10); // A slow device plays slower instead of falling behind.
  report(now);
  setTimeout(loop, Math.max(0, 33 - (performance.now() - now)));
}

async function recording() {
  const file = await fetch("azure-2024.ebbr");
  if (!file.ok) throw new Error(`The traffic recording did not load (${file.status}).`);
  const parts = [];
  let size = 0;
  for (const reader = file.body.getReader(); ; ) {
    const { done, value } = await reader.read();
    if (done) break;
    parts.push(value);
    size += value.length;
    postMessage({ type: "loading", size });
  }
  return new Uint8Array(await new Blob(parts).arrayBuffer());
}

async function boot() {
  const program = import("./ebb.js").then((module) => module.default());
  const [module, bytes] = await Promise.all([program, recording()]);
  engine = module;
  const at = engine._malloc(bytes.length);
  engine.HEAPU8.set(bytes, at);
  engine._ebb_load(at, bytes.length);
  engine._free(at);
  lamps = engine._malloc(500);
}

const waiting = [];
onmessage = ({ data }) => waiting.push(data);
boot().then(
  () => {
    const act = (message) => actions[message.type](message);
    waiting.forEach(act);
    onmessage = ({ data }) => act(data);
    last = performance.now();
    loop();
  },
  (error) => postMessage({ type: "failed", text: String(error.message ?? error) }),
);
