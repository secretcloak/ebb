// The part of the page about the power lines outside of the data center.
import { ALARM, FAILED, GridMap, shade } from "./map.js";

const $ = (id) => document.getElementById(id);
const percent = (share) => `${Math.round(share * 100)}%`;
const CALM = 20; // Seconds below the limit until the page says that the overload is over.

export class Outside {
  constructor(send) {
    this.send = send;
    this.latest = null;
    for (const button of document.querySelectorAll("input[name=side]")) button.addEventListener("change", () => this.render());
    $("break-line").addEventListener("click", () => {
      if (this.latest?.outage) send("repair line");
      else this.break(Number($("line").value));
    });
    $("line").addEventListener("change", () => this.break(Number($("line").value)));
    const legend = { "Half full": shade(0.5), "At its limit": shade(1), Overloaded: ALARM, Failed: FAILED };
    for (const [name, color] of Object.entries(legend)) {
      const item = document.createElement("li");
      const mark = document.createElement("i");
      if (name === "Failed") mark.textContent = "×";
      else mark.style.background = color;
      item.append(mark, name);
      $("grid-legend").append(item);
    }
  }

  name(line) {
    const { branches, station_of, stations } = this.table;
    const ends = branches[line].slice(0, 2).map((bus) => stations[station_of[bus]][0]);
    return ends[0] === ends[1] ? `The transformer in ${ends[0]}` : ends.join(" to ");
  }

  start({ table, dangers }) {
    this.table = table;
    const chosen = new Set(dangers.map(({ broken }) => broken));
    const group = (label, lines) => {
      const element = document.createElement("optgroup");
      element.label = label;
      element.append(...lines.map((line) => new Option(this.name(line), line)));
      $("line").append(element);
    };
    group("Overloads another one", dangers.map(({ broken }) => broken));
    const harmless = table.may_fail.filter((line) => !chosen.has(line));
    group("Harmless", harmless.sort((a, b) => this.name(a).localeCompare(this.name(b), "en", { numeric: true })));
    this.map = new GridMap($("map"), table, {
      onHover: (line) => {
        this.hover = line;
        this.renderHint();
      },
      onLine: (line) => this.break(line),
    });
    this.render();
  }

  break(line) {
    if (this.latest?.busy) return;
    if (!this.table.may_fail.includes(line)) {
      this.refused = line;
      this.renderHint();
      return;
    }
    this.refused = null;
    $("line").value = line;
    this.send("break line", { line });
  }

  show(message) {
    this.latest = message;
    this.render();
  }

  render() {
    if (!this.table || !this.latest) return;
    const without = $("without").checked;
    const { flows, megawatts, outage, busy } = this.latest;
    const flow = flows[without ? 1 : 0];
    this.map.show(flow, outage);
    $("grid-megawatts").textContent = Math.round(megawatts[without ? 1 : 0]);
    $("break-line").textContent = outage ? "Repair the line" : "Break this line";
    $("break-line").disabled = busy && !outage;
    $("line").disabled = busy;
    const text = this.describe(outage, flow, busy, without);
    if ($("grid-state").textContent !== text) $("grid-state").textContent = text;
    this.renderHint();
  }

  describe(outage, flow, busy, without) {
    if (!outage) return busy ? "Every line is within its limit. The data center is in an emergency, so no line can be broken now." : "Every line is within its limit.";
    const { broken, line, load, above, called, calm } = outage;
    const failed = `${this.name(broken)} has failed.`;
    if (load <= 1) return `${failed} The other lines can carry its power, so nothing else has to happen.`;
    const other = this.name(line);
    if (!called) return `${failed} ${other} carries ${percent(load)} of its limit. The grid operator is calling.`;
    if (without) return `${failed} Without Ebb, ${other} would still carry ${percent(flow[2 * line])} of its limit.`;
    if (calm < CALM) return `${failed} ${other} carried ${percent(load)} of its limit. The data center is giving up power.`;
    return `${other} is within its limit again. It was overloaded for ${above} seconds.`;
  }

  renderHint() {
    let text = "Point at a line to see what it carries. Click it to break it.";
    if (this.refused != null) text = `${this.name(this.refused)} is the only line to a place, so breaking it would only turn the lights off there. Try another one.`;
    else if (this.hover != null && this.latest) {
      const load = this.latest.flows[$("without").checked ? 1 : 0][2 * this.hover];
      text = `${this.name(this.hover)}: ${this.latest.outage?.broken === this.hover ? "failed" : `${percent(load)} of its limit`}`;
    }
    $("grid-hint").textContent = text;
  }
}
