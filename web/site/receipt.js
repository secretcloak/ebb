// Makes the signed receipt of an emergency, and lets the visitor try to forge it.
import { Tree, check } from "./check.js";

const READING_SECONDS = 10;
const encode = (text) => new TextEncoder().encode(text);
const toHex = (buffer) => Array.from(new Uint8Array(buffer), (b) => b.toString(16).padStart(2, "0")).join("");

async function newKey() {
  const { privateKey, publicKey } = await crypto.subtle.generateKey("Ed25519", true, ["sign", "verify"]);
  return { privateKey, name: toHex(await crypto.subtle.exportKey("raw", publicKey)) };
}

async function sign(key, kind, fields) {
  const text = [`ebb ${kind} 1`, ...Object.entries(fields).map(([name, value]) => `${name} ${value}`)].join("\n");
  return [text, toHex(await crypto.subtle.sign("Ed25519", key.privateKey, encode(text)))];
}

// In a real data center these keys live in three places. Here one page plays all three parts.
async function record({ start, target, usual, joules }) {
  const [site, meter, grid] = await Promise.all([newKey(), newKey(), newKey()]);
  const seconds = joules.length * READING_SECONDS;
  const promise = await sign(site, "promise", {
    site: site.name,
    meter: meter.name,
    made: start,
    start,
    seconds,
    watts: Math.floor(target),
    usual: Math.round(usual),
  });
  const seen = new Tree();
  await seen.append(encode(promise.join("\n")));
  const call = await sign(grid, "call", {
    promise: toHex(await crypto.subtle.digest("SHA-256", encode(promise[0]))),
    at: start,
    size: 1,
    root: await seen.root(),
  });
  const readings = await Promise.all(
    joules.map((energy, number) =>
      sign(meter, "reading", {
        number,
        start: start + number * READING_SECONDS,
        seconds: READING_SECONDS,
        joules: Math.round(energy),
      }),
    ),
  );
  return { site, gridKey: grid.name, entries: [promise, call, ...readings] };
}

// The site may always rebuild its own ledger, so every forgery gets a fresh root and signature.
async function close(entries, site) {
  const tree = new Tree();
  for (const entry of entries) await tree.append(encode(entry.join("\n")));
  const checkpoint = await sign(site, "checkpoint", { size: tree.size, root: await tree.root() });
  return { format: "ebb receipt 1", first: 0, before: [], call: 1, entries, checkpoint };
}

const FIRST_READING = 2; // After the promise and the call.

export class Receipt {
  constructor(section) {
    this.section = section;
    this.part = (name) => section.querySelector(`[data-part="${name}"]`);
    this.turn = 0; // Grows with every change, so that a slow answer cannot overwrite a newer one.
    this.part("reading").addEventListener("input", () => this.choose());
    for (const button of section.querySelectorAll("button[data-cheat]")) {
      button.addEventListener("click", () => this.cheat(button.dataset.cheat));
    }
    this.part("save").addEventListener("click", () => this.save());
  }

  clear() {
    this.turn += 1;
    this.section.hidden = true;
  }

  async show(evidence) {
    this.clear();
    const turn = this.turn;
    let made;
    try {
      made = await record(evidence);
    } catch {
      return; // A browser without Ed25519 shows the rest of the page as usual.
    }
    if (turn !== this.turn) return;
    this.made = made;
    this.target = evidence.target;
    const slider = this.part("reading");
    slider.max = evidence.joules.length - 1;
    slider.value = Math.round(evidence.joules.length / 2);
    this.section.hidden = false;
    this.choose();
    await this.cheat("none");
  }

  get place() {
    return FIRST_READING + Number(this.part("reading").value);
  }

  choose() {
    this.part("number").textContent = this.part("reading").value;
    this.part("statement").textContent = this.made.entries[this.place].join("\nsigned ");
  }

  async cheat(kind) {
    const turn = ++this.turn;
    const { site, gridKey, entries } = this.made;
    const { place } = this;
    let changed = entries;
    let shown = place;
    const resign = async (text) => [text, toHex(await crypto.subtle.sign("Ed25519", site.privateKey, encode(text)))];
    if (kind === "lower") {
      const text = entries[place][0].replace(/joules (\d+)/, (_, joules) => `joules ${Math.round(joules * 0.8)}`);
      changed = entries.with(place, await resign(text));
    } else if (kind === "delete") {
      changed = entries.toSpliced(place, 1);
      shown = null;
    } else if (kind === "promise") {
      const text = entries[0][0].replace(/watts (\d+)/, (_, watts) => `watts ${Math.round(watts * 1.2)}`);
      changed = entries.with(0, await resign(text));
      shown = 0;
    }
    const receipt = await close(changed, site);
    const result = await check(receipt, gridKey);
    if (turn !== this.turn) return;
    this.receipt = receipt;
    const answer = this.part("answer");
    answer.dataset.genuine = result.genuine;
    answer.textContent = result.genuine
      ? `Genuine. ${changed.length} signatures and the ledger add up, and the promise was ${result.kept ? "kept" : "not kept"}.`
      : `Refused: ${result.problem}.`;
    this.part("statement").textContent = shown === null ? "This reading is gone." : changed[shown].join("\nsigned ");
    this.part("undo").disabled = kind === "none";
  }

  save() {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([JSON.stringify(this.receipt, null, 1)], { type: "application/json" }));
    link.download = "ebb-receipt.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    this.part("command").textContent = `node checker/cli.js ebb-receipt.json --grid-key ${this.made.gridKey}`;
    this.part("saved").hidden = false;
  }
}
