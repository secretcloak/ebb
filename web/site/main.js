import { Chart } from "./chart.js";
import { Floor, LAMPS } from "./floor.js";
import { Outside } from "./outside.js";
import { Receipt } from "./receipt.js";

const $ = (id) => document.getElementById(id);
const worker = new Worker("worker.js", { type: "module" });
const send = (type, more = {}) => worker.postMessage({ type, ...more });

const chart = new Chart($("chart"));
const floor = new Floor($("floor"), (rack) => running && send("break", { rack }));
const outside = new Outside(send);
const receipt = new Receipt($("receipt"));
const cells = [...$("people").querySelectorAll("tbody tr")].map((row) => row.querySelectorAll("td"));
const legend = LAMPS.map(({ name, color }) => {
  const item = document.createElement("li");
  const lamp = document.createElement("i");
  lamp.style.background = color;
  const text = document.createElement("span");
  item.append(lamp, text);
  $("legend").append(item);
  return { item, text, name };
});

let generation = -1;
let running = false;
let paused = false;
let eventOn = false;
let shownWatts = null;

const seconds = (value) => (value < 10 ? `${value.toFixed(2)} s` : `${value.toFixed(1)} s`);
const stamp = (time, options) => new Date(time * 1000).toLocaleString("en-GB", { timeZone: "UTC", ...options });

function restart() {
  running = false;
  for (const id of ["emergency", "break", "repair", "pause"]) $(id).disabled = true;
  $("state").textContent = "Starting the data center";
  send("start", { hours: Number($("hour").value) });
}

function describe({ phase, shortfall, held, slowed }) {
  if (phase === 1 && shortfall > 3000) return `Out of reach by ${Math.round(shortfall / 1000)} kW without hurting urgent requests`;
  if (phase === 1) return slowed ? "Emergency. Letting go of power, in slow motion" : "Emergency. Holding power down";
  if (phase === 2) return `Catching up on ${held.toLocaleString("en")} requests`;
  return "Running normally";
}

const handlers = {
  loading({ size }) {
    $("state").textContent = `Loading recorded traffic, ${(size / 1e6).toFixed(1)} MB so far`;
  },
  start() {
    chart.reset();
    shownWatts = null;
    $("log").replaceChildren();
    $("verdict").hidden = true;
    receipt.clear();
    $("people-note").hidden = false;
    cells.forEach((row) => row.forEach((cell) => (cell.textContent = "–")));
  },
  state(m) {
    chart.add(m.samples);
    chart.draw();
    floor.show(m.lamps);
    floor.counts().forEach((count, i) => {
      legend[i].item.hidden = count === 0;
      legend[i].text.textContent = `${legend[i].name} ${count}`;
    });
    if (m.samples.length) {
      const now = m.samples.reduce((sum, s) => sum + s[1], 0) / m.samples.length;
      const weight = Math.min(1, m.samples.length / 5);
      shownWatts = shownWatts === null ? now : shownWatts + weight * (now - shownWatts);
      $("watts").textContent = Math.round(shownWatts / 1000);
    }
    $("clock").textContent = stamp(m.time, { weekday: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });
    $("state").textContent = paused ? "Paused" : describe(m);
    eventOn = m.phase === 1;
    $("emergency").textContent = eventOn ? "End the emergency" : "Grid emergency";
    $("break").disabled = !m.canBreak;
    $("repair").disabled = m.broken === 0;
    if (!running) {
      running = true;
      $("emergency").disabled = $("pause").disabled = false;
    }
    if (m.quality) {
      const { urgentFirst, urgentTotal, standardTotal } = m.quality;
      [urgentFirst, urgentTotal, standardTotal].forEach((pair, row) =>
        pair.forEach((value, column) => (cells[row][column].textContent = value > 0 ? seconds(value) : "–")),
      );
      cells[3][0].textContent = `${m.held.toLocaleString("en")} requests`;
      cells[3][1].textContent = "none";
    }
  },
  event(m) {
    chart.events.push(m);
    receipt.clear();
    $("verdict").hidden = true;
    $("people-note").hidden = true;
  },
  "cut short"(m) {
    chart.events[chart.events.length - 1].end = m.time;
  },
  verdict(m) {
    $("verdict").textContent = m.text;
    $("verdict").dataset.kept = { true: "yes", false: "no" }[m.kept] ?? "";
    $("verdict").hidden = false;
  },
  grid(m) {
    outside.start(m);
  },
  flow(m) {
    outside.show(m);
  },
  evidence(m) {
    receipt.show(m);
  },
  log(m) {
    const item = document.createElement("li");
    const time = document.createElement("time");
    time.textContent = stamp(m.time, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    const text = document.createElement("span");
    text.textContent = m.text;
    item.append(time, text);
    $("log").prepend(item);
  },
  failed(m) {
    $("state").textContent = `The simulation could not start. ${m.text} Reload the page to try again.`;
  },
};

worker.onmessage = ({ data }) => {
  if (data.type === "start") generation = data.generation;
  if (data.generation !== undefined && data.generation !== generation) return;
  handlers[data.type](data);
};
worker.onerror = () => handlers.failed({ text: "This browser may be too old." });

$("emergency").addEventListener("click", () => (eventOn ? send("end") : send("event", { cut: Number($("cut").value) })));
$("break").addEventListener("click", () => send("break"));
$("repair").addEventListener("click", () => send("repair"));
$("hour").addEventListener("change", restart);
$("speed").addEventListener("change", () => send("speed", { value: Number($("speed").value) }));
$("pause").addEventListener("click", () => {
  paused = !paused;
  $("pause").textContent = paused ? "Resume" : "Pause";
  send("pause", { value: paused });
});
send("speed", { value: Number($("speed").value) });
restart();
