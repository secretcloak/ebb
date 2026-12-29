// The scenes of the film. Nothing here looks at a clock: play(scene, t) shows the picture at t seconds.
const $ = (id) => document.getElementById(id);
const frame = $("demo");
const inside = (selector) => frame.contentDocument.querySelector(selector);
const smooth = (x) => { const c = Math.min(1, Math.max(0, x)); return c * c * (3 - 2 * c); };
const mix = (a, b, x) => a + (b - a) * x;
const VIEW = { width: 1920, height: 890 };

// Results of the benchmark, for the scene with the rivals.
const entries = async () => {
  const names = ["agreed", "powerslider", "uniform", "tiers", "polca"];
  const all = await Promise.all(names.map(async (name) => ({ name, ...(await (await fetch(`cuts/${name}.json`)).json()) })));
  return all.sort((a, b) => b.score - a.score);
};
const SHORT = { agreed: "Ebb", powerslider: "PowerSlider style", uniform: "Same cap for every GPU", tiers: "Emerald AI style", polca: "POLCA style" };

const demo = "demo/index.html";
const click = (selector) => () => inside(selector).click();
const choose = (selector, value) => () => {
  inside(selector).value = value;
  inside(selector).dispatchEvent(new Event("change"));
};

// camera: [second, element, how much wider the picture is than the element].
export const SCENES = {
  opening: {
    seconds: 9,
    cards: [
      [0, 4.4, "<h1>For a few hours a year, the power grid is full.</h1>"],
      [4.4, 9, "<h1>AI data centers could step back in those hours.</h1><p>But who would believe them?</p>"],
    ],
  },
  cut: {
    page: demo,
    seconds: 19,
    camera: [[0, ".console", 1.04], [2.5, ".console", 1.04], [16, ".console", 1.04]],
    says: [
      [0, 3.6, "1,000 simulated GPUs answer real recorded requests."],
      [3.6, 9.6, "The grid asks for 25% less power."],
      [9.6, 14.2, "Ebb packs the work onto fewer servers and lets the empty ones sleep."],
      [14.2, 19, "Work that can wait, waits. Urgent requests go on."],
    ],
    hand: [[1.6, "#emergency"], [3.4, "#emergency"]],
    acts: [[3.4, click("#emergency")]],
  },
  people: {
    page: demo,
    seconds: 11,
    before: [choose("#speed", "300"), click("#emergency")],
    warm: 4.2,
    camera: [[0, ".recorder", 1.05], [4.6, ".recorder", 1.05], [6.2, ".below", 1.05]],
    says: [
      [0, 5, "Red is the power with Ebb. Grey is the same data center without it."],
      [5, 11, "The slowest 1% of urgent requests hardly notice."],
    ],
  },
  proof: {
    page: demo,
    seconds: 13,
    before: [choose("#speed", "300"), click("#emergency")],
    warm: 15,
    camera: [[0, "#receipt", 1.08]],
    says: [
      [0, 4.6, "Every ten seconds the meter signs what it saw."],
      [4.6, 9, "Change one reading, and the receipt no longer adds up."],
      [9, 13, "Anyone can check it. It takes no trust in the data center."],
    ],
    hand: [[2, '[data-cheat="lower"]'], [4.4, '[data-cheat="lower"]'], [6, '[data-cheat="lower"]']],
    acts: [[4.4, click('[data-cheat="lower"]')]],
  },
  lines: {
    page: demo,
    seconds: 18,
    slow: [3.2, 9.2, 0.27],
    camera: [[0, ".outside .console", 1.04]],
    says: [
      [0, 3.4, "Why does the grid care? Because any power line can fail."],
      [3.4, 8.8, "In slow motion: another line has to carry its power, and is overloaded."],
      [8.8, 13.2, "Ebb gives up power within seconds. The line is safe again."],
      [13.2, 18, "Without Ebb it stays overloaded, so the grid must always keep room for this."],
    ],
    hand: [[1.4, "#break-line"], [3.2, "#break-line"], [11.4, "#without"], [13.2, "#without"]],
    acts: [[3.2, click("#break-line")], [13.2, click("#without")]],
  },
  rivals: {
    seconds: 9,
    bars: [0.4, 2.2],
    cards: [[0, 9, ""]],
  },
  ending: {
    seconds: 9,
    cards: [
      [0, 9, "<h1>Promise a power cut.<br>Keep it. Prove it.</h1><p>Open source. One command makes the results again.<br>All of it is simulated so far.</p><p>secretcloak.github.io/ebb</p>"],
    ],
  },
};

function box(selector) {
  const { left, top, width, height } = inside(selector).getBoundingClientRect();
  return { left, top, width, height };
}

// Where the camera has to be to show an element: the scale, and the corner of the page.
function sight(selector, wider) {
  const { left, top, width, height } = box(selector);
  const scale = Math.min(VIEW.width / (width * wider), VIEW.height / (height * wider));
  return { scale, x: VIEW.width / 2 - scale * (left + width / 2), y: VIEW.height / 2 - scale * (top + height / 2) };
}

function along(stops, t, read) {
  const next = stops.findIndex(([at]) => at > t);
  if (next === 0 || stops.length === 1) return read(stops[0]);
  if (next === -1) return read(stops.at(-1));
  const [a, b] = [stops[next - 1], stops[next]];
  const [from, to, x] = [read(a), read(b), smooth((t - a[0]) / (b[0] - a[0]))];
  return Object.fromEntries(Object.keys(from).map((key) => [key, mix(from[key], to[key], x)]));
}

let scene;
let done;
let results;

window.begin = async (name) => {
  scene = SCENES[name];
  done = 0;
  results = scene.bars ? await entries() : null;
  if (scene.page) {
    frame.src = scene.page;
    await new Promise((ready) => frame.addEventListener("load", ready, { once: true }));
  }
  await document.fonts.ready;
  return { seconds: scene.seconds, warm: scene.warm ?? 0, page: Boolean(scene.page) };
};
window.prepare = () => scene.before?.forEach((act) => act());

window.play = (t) => {
  for (const [at, act] of (scene.acts ?? []).slice(done)) {
    if (t < at) break;
    act();
    done += 1;
  }
  const now = (parts) => parts?.find(([from, to]) => t >= from && t < to);
  // Words come and go within a third of a second.
  const shown = (part) => Math.min(smooth((t - part[0]) / 0.35), part[1] >= scene.seconds ? 1 : smooth((part[1] - t) / 0.25));
  if (scene.page) {
    const { scale, x, y } = along(scene.camera, t, ([, selector, wider]) => sight(selector, wider));
    frame.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
    const said = now(scene.says);
    $("says").textContent = said?.[2] ?? "";
    $("says").style.opacity = said ? shown(said) : 0;
    const visible = scene.hand && t >= scene.hand[0][0] - 0.9;
    $("hand").toggleAttribute("hidden", !visible);
    if (visible) {
      const place = ([, selector]) => {
        const { left, top, width, height } = box(selector);
        return { x: x + scale * (left + width * 0.62), y: y + scale * (top + height * 0.55) };
      };
      const first = scene.hand[0];
      const entering = [[first[0] - 0.9, null], ...scene.hand];
      const at = along(entering, t, (stop) => (stop[1] ? place(stop) : { x: 1700, y: 900 }));
      const pressed = scene.acts.some(([when]) => Math.abs(t - when) < 0.12);
      $("hand").style.transform = `translate(${at.x}px, ${at.y}px) scale(${pressed ? 0.85 : 1})`;
    }
  }
  const card = now(scene.cards);
  $("card").hidden = !card;
  if (card) {
    if (results) {
      const [from, length] = scene.bars;
      const grown = smooth((t - from) / length);
      const rows = results.map(({ name, score }) => `<span>${SHORT[name]}</span><div><i class="${name === "agreed" ? "ours" : ""}" style="width:${(grown * score * 9.2).toFixed(1)}px"></i>${Math.round(grown * score)}</div>`);
      $("card").innerHTML = `<h1 style="font-size:64px">The same 54 emergencies for everyone</h1><div class="bars">${rows.join("")}</div><p style="font-size:34px">${LINE}</p>`;
    } else $("card").innerHTML = card[2];
    $("card").style.color = `rgb(223 233 224 / ${shown(card)})`;
    for (const part of $("card").children) part.style.opacity = shown(card);
  }
  $("shade").style.opacity = 1 - Math.min(smooth(t / 0.4), smooth((scene.seconds - t) / 0.4));
  const [from, to, pace] = scene.slow ?? [0, 0, 1];
  return t >= from && t < to ? pace : 1; // How fast the demo has to run.
};
const LINE = "Score of 100. We rebuilt the rivals from their papers. On small cuts some of them beat Ebb's first planner, so Ebb learned from them.";
// Everything the film says, for those who cannot see it.
window.words = async () => {
  const scores = (await entries()).map(({ name, score }) => `${SHORT[name]}: ${Math.round(score)}.`).join(" ");
  const plain = (code) => {
    const page = new DOMParser().parseFromString(code.replaceAll("<br>", " ").replaceAll("</h1>", "</h1> ").replaceAll("</p>", "</p> "), "text/html");
    return page.body.textContent.trim();
  };
  return Object.values(SCENES).flatMap((part) => (part.bars ? [`The same 54 emergencies for everyone. ${scores} ${LINE}`] : (part.says ?? part.cards).map((said) => plain(said[2]))));
};
window.scenes = Object.fromEntries(Object.entries(SCENES).map(([name, { seconds }]) => [name, seconds]));
