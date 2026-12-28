// A strip chart: power over the last 50 minutes, with Ebb and without.
const WINDOW = 3000; // Seconds of paper that are visible.
const TOP = 750; // Kilowatts at the top of the paper.
const BIN = 10; // Seconds averaged into one point.
const EDGE = { left: 46, right: 10, top: 26, bottom: 24 };

const clock = (time) => new Date(time * 1000).toISOString().slice(11, 16);

export class Chart {
  constructor(canvas) {
    this.canvas = canvas;
    this.pointer = null;
    this.reset();
    new ResizeObserver(() => this.resize()).observe(canvas);
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => this.resize());
    canvas.addEventListener("pointermove", (e) => this.point(e.offsetX));
    canvas.addEventListener("pointerdown", (e) => this.point(e.offsetX));
    canvas.addEventListener("pointerleave", () => this.point(null));
    canvas.addEventListener("blur", () => this.point(null));
    canvas.addEventListener("keydown", (e) => {
      const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (!step) return;
      e.preventDefault();
      const right = this.canvas.clientWidth - EDGE.right;
      this.point(Math.min(right, Math.max(EDGE.left, (this.pointer ?? right) + step * 8)));
    });
  }

  reset() {
    this.points = []; // [time, kW, twin's kW or null]
    this.bin = [];
    this.events = [];
  }

  point(x) {
    this.pointer = x;
    this.draw();
  }

  resize() {
    const ratio = Math.min(3, devicePixelRatio || 1);
    this.canvas.width = Math.round(this.canvas.clientWidth * ratio);
    this.canvas.height = Math.round(this.canvas.clientHeight * ratio);
    this.ratio = ratio;
    const style = getComputedStyle(this.canvas);
    this.color = Object.fromEntries(["ink", "soft", "paper", "paper-line", "pen", "twin", "target"].map((name) => [name, style.getPropertyValue(`--${name}`).trim()]));
    this.font = `13px ${style.fontFamily}`;
    this.draw();
  }

  add(samples) {
    for (const [time, watts, twin] of samples) {
      // A twin that has just started belongs to a new point.
      if (this.bin.length && (this.bin[0][2] === null) !== (twin === null)) this.close();
      this.bin.push([time, watts, twin]);
      if (this.bin.length === BIN) this.close();
    }
    const oldest = this.latest() - WINDOW - BIN;
    while (this.points.length && this.points[0][0] < oldest) this.points.shift();
  }

  close() {
    const n = this.bin.length;
    const mean = (k) => this.bin.reduce((sum, s) => sum + s[k], 0) / n / 1000;
    this.points.push([this.bin[n - 1][0], mean(1), this.bin[0][2] === null ? null : mean(2)]);
    this.bin = [];
  }

  latest() {
    return this.points.length ? this.points[this.points.length - 1][0] : 0;
  }

  draw() {
    const { canvas, points, color } = this;
    if (!color || !canvas.width) return;
    const g = canvas.getContext("2d");
    g.setTransform(this.ratio, 0, 0, this.ratio, 0, 0);
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    g.clearRect(0, 0, width, height);
    if (!points.length) return;

    const from = Math.max(points[0][0], this.latest() - WINDOW);
    const x = (t) => EDGE.left + ((t - from) / WINDOW) * (width - EDGE.left - EDGE.right);
    const y = (kw) => EDGE.top + (1 - kw / TOP) * (height - EDGE.top - EDGE.bottom);
    const line = (path, stroke, thick, dash = []) => {
      g.beginPath();
      path.forEach(([a, b], i) => (i ? g.lineTo(a, b) : g.moveTo(a, b)));
      g.strokeStyle = stroke;
      g.lineWidth = thick;
      g.setLineDash(dash);
      g.lineJoin = "round";
      g.stroke();
      g.setLineDash([]);
    };

    g.font = this.font;
    g.textBaseline = "middle";
    g.textAlign = "right";
    for (let kw = 0; kw <= 600; kw += 200) {
      line([[EDGE.left, y(kw)], [width - EDGE.right, y(kw)]], color["paper-line"], 1);
      g.fillStyle = color.soft;
      g.fillText(String(kw), EDGE.left - 8, y(kw));
    }
    g.fillText("kW", EDGE.left - 8, y(TOP) + 2);
    g.textAlign = "center";
    for (let t = Math.ceil(from / 600) * 600; t < from + WINDOW; t += 600) {
      line([[x(t), EDGE.top], [x(t), height - EDGE.bottom]], color["paper-line"], 1);
      if (x(t) > EDGE.left + 18 && x(t) < width - EDGE.right - 18) g.fillText(clock(t), x(t), height - 11);
    }

    g.save();
    g.beginPath();
    g.rect(EDGE.left, 0, width - EDGE.left - EDGE.right, height);
    g.clip();
    const both = points.filter((p) => p[2] !== null);
    if (both.length > 1) {
      g.beginPath();
      both.forEach((p, i) => (i ? g.lineTo(x(p[0]), y(p[2])) : g.moveTo(x(p[0]), y(p[2]))));
      for (let i = both.length - 1; i >= 0; i--) g.lineTo(x(both[i][0]), y(both[i][1]));
      g.fillStyle = color.pen;
      g.globalAlpha = 0.09;
      g.fill();
      g.globalAlpha = 1;
      line(both.map((p) => [x(p[0]), y(p[2])]), color.twin, 2);
    }
    for (const e of this.events) line([[x(e.start), y(e.target / 1000)], [x(e.end), y(e.target / 1000)]], color.target, 1.5, [6, 4]);
    line(points.map((p) => [x(p[0]), y(p[1])]), color.pen, 2.5);
    this.labels(g, x, y, both);
    g.restore();
    if (this.pointer !== null) this.inspect(g, x, y, from, width, height);
  }

  // Names each line where it has room, in ink next to a stroke of its color.
  labels(g, x, y, both) {
    const { color, points } = this;
    const put = (text, left, top, stroke, dash) => {
      g.textAlign = "left";
      g.strokeStyle = stroke;
      g.lineWidth = 2.5;
      g.setLineDash(dash ?? []);
      g.beginPath();
      g.moveTo(left, top);
      g.lineTo(left + 16, top);
      g.stroke();
      g.setLineDash([]);
      g.fillStyle = color.ink;
      g.fillText(text, left + 22, top);
    };
    const event = this.events[this.events.length - 1];
    if (!event || !both.length) {
      put("Power", Math.max(EDGE.left + 10, x(points[0][0]) + 10), 13, color.pen);
      return;
    }
    put("With Ebb", EDGE.left + 10, 13, color.pen);
    put("Without", EDGE.left + 116, 13, color.twin);
    put("Target", EDGE.left + 212, 13, color.target, [6, 4]);
  }

  inspect(g, x, y, from, width, height) {
    const { points, color } = this;
    const at = from + ((this.pointer - EDGE.left) / (width - EDGE.left - EDGE.right)) * WINDOW;
    if (at < from || at > this.latest() + BIN) return;
    const p = points.reduce((best, q) => (Math.abs(q[0] - at) < Math.abs(best[0] - at) ? q : best));
    g.strokeStyle = color.soft;
    g.lineWidth = 1;
    g.beginPath();
    g.moveTo(x(p[0]), EDGE.top);
    g.lineTo(x(p[0]), height - EDGE.bottom);
    g.stroke();
    const rows = [clock(p[0]), `With Ebb  ${p[1].toFixed(0)} kW`];
    if (p[2] === null) rows[1] = `${p[1].toFixed(0)} kW`;
    else rows.push(`Without  ${p[2].toFixed(0)} kW`);
    const wide = Math.max(...rows.map((r) => g.measureText(r).width)) + 20;
    const left = x(p[0]) + wide + 12 > width ? x(p[0]) - wide - 8 : x(p[0]) + 8;
    const top = y(260);
    g.fillStyle = color.paper;
    g.strokeStyle = color.soft;
    g.beginPath();
    g.rect(left, top, wide, rows.length * 20 + 10);
    g.fill();
    g.stroke();
    g.fillStyle = color.ink;
    g.textAlign = "left";
    rows.forEach((row, i) => g.fillText(row, left + 10, top + 15 + i * 20));
  }
}
