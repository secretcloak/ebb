// The data center seen from above: ten racks of 25 servers, with one lamp for each of 1,000 GPUs.
export const RACKS = 10;
const SERVERS = 25;
const GPUS = 4;
const FULL = 130; // Requests at once that make a lamp shine fully.

// In the order of the engine's Lamp values.
export const LAMPS = [
  { name: "Idle", color: "#45584c" },
  { name: "Urgent", color: "#d98a1f" },
  { name: "Standard", color: "#2f9e74" },
  { name: "Flexible", color: "#5b8def" },
  { name: "Any request", color: "#b9cbb9" },
  { name: "Asleep", color: "#24342b" },
  { name: "Broken", color: "#e5484d" },
];
const IDLE = 0;
const ASLEEP = 5;
const BROKEN = 6;

export class Floor {
  constructor(canvas, onRack) {
    this.canvas = canvas;
    this.lamps = null;
    new ResizeObserver(() => this.resize()).observe(canvas);
    canvas.addEventListener("click", (e) => onRack(Math.min(RACKS - 1, Math.floor((e.offsetX / canvas.clientWidth) * RACKS))));
  }

  resize() {
    const ratio = Math.min(3, devicePixelRatio || 1);
    const width = Math.round(this.canvas.clientWidth * ratio);
    if (width === 0) return;
    this.canvas.width = width;
    this.canvas.height = Math.round(width * 0.56);
    this.draw();
  }

  show(lamps) {
    this.lamps = lamps;
    this.draw();
  }

  draw() {
    const { canvas, lamps } = this;
    const g = canvas.getContext("2d");
    g.clearRect(0, 0, canvas.width, canvas.height);
    if (!lamps) return;
    const aisle = canvas.width * 0.016;
    const rack = (canvas.width - aisle * (RACKS - 1)) / RACKS;
    const w = rack / GPUS;
    const h = canvas.height / SERVERS;
    const gap = Math.max(1, Math.round(w * 0.14));
    for (let i = 0; i < RACKS * SERVERS; i++) {
      const kind = lamps[2 * i];
      const running = lamps[2 * i + 1];
      const x = Math.floor(i / SERVERS) * (rack + aisle);
      const y = (i % SERVERS) * h;
      const steady = kind === IDLE || kind === ASLEEP || kind === BROKEN;
      g.fillStyle = LAMPS[kind].color;
      g.globalAlpha = steady ? 1 : running === 0 ? 0.3 : 0.72 + 0.28 * Math.min(1, running / FULL);
      for (let gpu = 0; gpu < GPUS; gpu++) {
        const left = Math.round(x + gpu * w);
        const top = Math.round(y);
        const wide = Math.round(w) - gap;
        const tall = Math.round(h) - gap;
        if (kind === BROKEN) g.fillRect(left, top + Math.floor(tall / 2) - 1, wide, Math.max(2, Math.round(tall * 0.2)));
        else g.fillRect(left, top, wide, tall);
      }
    }
    g.globalAlpha = 1;
  }

  counts() {
    const counts = new Array(LAMPS.length).fill(0);
    for (let i = 0; i < this.lamps.length; i += 2) counts[this.lamps[i]] += GPUS;
    return counts;
  }
}
