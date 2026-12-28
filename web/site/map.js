// The power lines around the data center. The closer a place is to it, the larger the map gets,
// because that is where the lines are short and where most happens.
const EDGE = 26;
const KM_PER_DEGREE = 111;
const LENS = 0.52; // 1 would be an ordinary map.
const NEAR = 14; // Pixels between the pointer and a line that it means.
const TOWNS = { "Peoria 1": "Peoria", "Bloomington 1": "Bloomington", "Champaign 1": "Champaign", "Decatur 2": "Decatur", "Springfield 4": "Springfield" };
const CENTER = "#d98a1f";
export const ALARM = "#ff5a48";
export const FAILED = "#93a89b";
const QUIET = [66, 94, 80];
const FULL = [214, 236, 220];

// One hue from dim to bright, up to the limit.
export function shade(load) {
  const t = Math.min(1, Math.max(0, load)) ** 1.5;
  return `rgb(${QUIET.map((from, i) => Math.round(from + t * (FULL[i] - from))).join(" ")})`;
}

const between = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];

export class GridMap {
  constructor(canvas, table, { onHover, onLine }) {
    this.canvas = canvas;
    this.table = table;
    this.flow = null;
    this.outage = null;
    this.hover = null;
    this.still = matchMedia("(prefers-reduced-motion: reduce)");
    const mayFail = new Set(table.may_fail);
    const twins = new Map(); // Lines between the same two places lie side by side.
    this.lines = [];
    this.inside = []; // Transformers.
    table.branches.forEach(([from, to], index) => {
      const ends = [table.station_of[from], table.station_of[to]];
      if (ends[0] === ends[1]) return this.inside.push({ index, station: ends[0] });
      const key = [...ends].sort((a, b) => a - b).join();
      const side = twins.get(key) ?? 0;
      twins.set(key, side + 1);
      this.lines.push({ index, ends, side, mayFail: mayFail.has(index) });
    });
    new ResizeObserver(() => this.resize()).observe(canvas);
    const at = (e) => this.nearest(e.offsetX, e.offsetY);
    canvas.addEventListener("pointermove", (e) => {
      this.hover = at(e);
      canvas.style.cursor = this.hover === null ? "default" : "pointer";
      onHover(this.hover);
    });
    canvas.addEventListener("pointerleave", () => onHover((this.hover = null)));
    canvas.addEventListener("click", (e) => {
      const line = at(e);
      if (line !== null) onLine(line);
    });
    const draw = (now) => {
      if (this.visible) this.draw(now / 1000);
      requestAnimationFrame(draw);
    };
    new IntersectionObserver(([entry]) => (this.visible = entry.isIntersecting)).observe(canvas);
    requestAnimationFrame(draw);
  }

  resize() {
    const ratio = Math.min(2, devicePixelRatio || 1);
    const { clientWidth: width, clientHeight: height } = this.canvas;
    if (width === 0) return;
    this.canvas.width = Math.round(width * ratio);
    this.canvas.height = Math.round(height * ratio);
    this.ratio = ratio;
    const { stations } = this.table;
    const middle = stations.reduce((sum, s) => sum + s[1], 0) / stations.length;
    const east = KM_PER_DEGREE * Math.cos((middle * Math.PI) / 180);
    const home = stations[this.table.center.station];
    const places = stations.map(([, latitude, longitude]) => {
      const [x, y] = [(longitude - home[2]) * east, (home[1] - latitude) * KM_PER_DEGREE];
      const larger = Math.max(1, Math.hypot(x, y)) ** (LENS - 1);
      return [x * larger, y * larger];
    });
    const [xs, ys] = [0, 1].map((axis) => places.map((p) => p[axis]));
    const [left, right, top, bottom] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const scale = Math.min((width - 2 * EDGE) / (right - left), (height - 2 * EDGE) / (bottom - top));
    this.places = places.map(([x, y]) => [width / 2 + (x - (left + right) / 2) * scale, height / 2 + (y - (top + bottom) / 2) * scale]);
    for (const line of this.lines) {
      const [a, b] = line.ends.map((end) => this.places[end]);
      const length = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
      const aside = 4 * line.side;
      const move = [(-(b[1] - a[1]) / length) * aside, ((b[0] - a[0]) / length) * aside];
      line.points = [a, b].map(([x, y]) => [x + move[0], y + move[1]]);
    }
  }

  nearest(x, y) {
    let best = null;
    let distance = NEAR;
    for (const { index, points } of this.lines) {
      const [[ax, ay], [bx, by]] = points;
      const [dx, dy] = [bx - ax, by - ay];
      const t = Math.min(1, Math.max(0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy || 1)));
      const away = Math.hypot(ax + t * dx - x, ay + t * dy - y);
      if (away < distance) [best, distance] = [index, away];
    }
    return best;
  }

  show(flow, outage) {
    this.flow = flow;
    this.outage = outage;
  }

  label(g, text, [x, y], color, beside = 0) {
    g.font = `700 13px ${this.font}`;
    const wide = g.measureText(text).width / 2;
    const at = Math.min(this.canvas.clientWidth - wide - 4, Math.max(wide + 4, beside ? x + beside + wide : x));
    const down = beside ? 5 : -12;
    g.lineWidth = 4;
    g.strokeStyle = "#14201a";
    g.fillStyle = color;
    g.textAlign = "center";
    g.strokeText(text, at, y + down);
    g.fillText(text, at, y + down);
  }

  draw(now) {
    const { canvas, flow, outage, places } = this;
    if (!places) return;
    this.font ??= getComputedStyle(canvas).fontFamily;
    const g = canvas.getContext("2d");
    g.setTransform(this.ratio, 0, 0, this.ratio, 0, 0);
    g.clearRect(0, 0, canvas.clientWidth, canvas.clientHeight);
    if (!flow) return;
    const moving = !this.still.matches;
    const stroke = ([a, b], color, width) => {
      g.strokeStyle = color;
      g.lineWidth = width;
      g.beginPath();
      g.moveTo(...a);
      g.lineTo(...b);
      g.stroke();
    };
    const overloaded = [];
    g.lineCap = "round";
    for (const { index, points } of this.lines) {
      if (index === outage?.broken) continue;
      const load = flow[2 * index];
      if (load > 1) overloaded.push({ load, points });
      else stroke(points, shade(load), index === this.hover ? 5 : 2.2);
      if (!moving) continue;
      // Dashes move the way the power flows, faster where there is more.
      const megawatts = flow[2 * index + 1];
      g.setLineDash([3, 15]);
      g.lineDashOffset = -Math.sign(megawatts) * now * (6 + Math.min(40, Math.abs(megawatts) / 5));
      stroke(points, "#ffffff70", 1.4);
      g.setLineDash([]);
    }
    for (const [x, y] of places) {
      g.fillStyle = "#7f9688";
      g.beginPath();
      g.arc(x, y, 2.3, 0, 7);
      g.fill();
    }
    g.font = `13px ${this.font}`;
    g.textAlign = "center";
    g.fillStyle = "#a9bdb0";
    this.table.stations.forEach(([name], i) => {
      if (TOWNS[name]) g.fillText(TOWNS[name], places[i][0], places[i][1] + 20);
    });
    const pulse = moving ? 0.5 + 0.5 * Math.sin(now * 7) : 0.5;
    for (const { load, points } of overloaded) {
      stroke(points, `rgb(255 90 72 / ${0.2 + 0.25 * pulse})`, 14);
      stroke(points, ALARM, 5);
      this.label(g, `${Math.round(load * 100)}%`, between(...points, 0.5), "#ffb3a8");
    }
    for (const { index, station } of this.inside) {
      const load = flow[2 * index];
      const failed = index === outage?.broken;
      if (load <= 1 && !failed) continue;
      g.strokeStyle = failed ? FAILED : ALARM;
      g.lineWidth = 4;
      g.beginPath();
      g.arc(...places[station], 9, 0, 7);
      g.stroke();
      this.label(g, failed ? "Failed" : `${Math.round(load * 100)}%`, places[station], failed ? "#dfe9e0" : "#ffb3a8");
    }
    const broken = this.lines.find((line) => line.index === outage?.broken);
    if (broken) {
      g.setLineDash([2, 7]);
      stroke(broken.points, FAILED, 3);
      g.setLineDash([]);
      const [x, y] = between(...broken.points, 0.5);
      for (const way of [1, -1]) stroke([[x - 6, y - 6 * way], [x + 6, y + 6 * way]], "#dfe9e0", 3);
    }
    const [x, y] = places[this.table.center.station];
    g.fillStyle = CENTER;
    g.fillRect(x - 7, y - 7, 14, 14);
    this.label(g, "Data center", [x, y], "#f3c98b", 14);
  }
}
