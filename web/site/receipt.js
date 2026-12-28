// Makes the signed receipt of an emergency, and lets the visitor try to forge it.
import { check } from "./check.js";
import { close, encode, record, toHex } from "./records.js";

const FIRST_READING = 2; // After the promise and the call.

// Another thread that seals readings and proves things about them. It starts when it is first needed.
class Prover {
  constructor() {
    this.waiting = new Map();
    this.worker = null;
  }

  ask(job, given) {
    if (!this.worker) {
      this.worker = new Worker(new URL("./prover.js", import.meta.url), { type: "module" });
      this.worker.onmessage = ({ data: { id, answer, problem } }) => {
        const { resolve, reject } = this.waiting.get(id);
        this.waiting.delete(id);
        if (problem) reject(new Error(problem));
        else resolve(answer);
      };
      this.worker.onerror = () => this.stop("the prover did not start");
    }
    const id = this.waiting.size ? Math.max(...this.waiting.keys()) + 1 : 0;
    return new Promise((resolve, reject) => {
      this.waiting.set(id, { resolve, reject });
      this.worker.postMessage({ id, job, ...given });
    });
  }

  stop(why) {
    this.worker?.terminate();
    this.worker = null;
    for (const { reject } of this.waiting.values()) reject(new Error(why));
    this.waiting.clear();
  }
}

export class Receipt {
  constructor(section) {
    this.section = section;
    this.part = (name) => section.querySelector(`[data-part="${name}"]`);
    this.prover = new Prover();
    this.turn = 0; // Grows with every change, so that a slow answer cannot overwrite a newer one.
    this.part("reading").addEventListener("input", () => this.choose());
    for (const button of section.querySelectorAll("button[data-cheat]")) {
      button.addEventListener("click", () => this.cheat(button.dataset.cheat));
    }
    this.part("private").addEventListener("change", () => this.cheat("none"));
    this.part("save").addEventListener("click", () => this.save());
  }

  clear() {
    this.turn += 1;
    this.section.hidden = true;
    this.prover.stop("another emergency began");
    this.sealed = null;
    this.part("private").checked = false;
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
    this.evidence = evidence;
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

  // The records as they are, either with readings or with seals.
  get honest() {
    return this.part("private").checked && this.sealed ? this.sealed : this.made;
  }

  choose() {
    this.part("number").textContent = this.part("reading").value;
    this.part("statement").textContent = this.honest.entries[this.place].join("\nsigned ");
  }

  say(text, genuine) {
    const answer = this.part("answer");
    if (genuine === undefined) delete answer.dataset.genuine;
    else answer.dataset.genuine = genuine;
    answer.textContent = text;
  }

  async seal() {
    this.say("Sealing the readings and making the proof. This takes a few seconds, or half a minute on a phone.");
    const { entries, meter } = this.made;
    const { start, target, joules } = this.evidence;
    const began = performance.now();
    this.sealed = await this.prover.ask("prove", {
      entries: entries.slice(0, FIRST_READING),
      meter,
      start,
      watts: Math.floor(target),
      joules: joules.map(Math.round),
    });
    this.sealed.seconds = (performance.now() - began) / 1000;
  }

  async cheat(kind) {
    const turn = ++this.turn;
    const secret = this.part("private").checked;
    try {
      if (secret && !this.sealed) await this.seal();
      if (turn === this.turn) await this.answer(kind, turn, secret);
    } catch (error) {
      if (turn === this.turn) this.say(`This did not work: ${error.message}.`);
    }
  }

  async answer(kind, turn, secret) {
    const { site, gridKey } = this.made;
    const { entries, proof } = this.honest;
    const { place } = this;
    let changed = entries;
    let shown = place;
    const resign = async (text) => [text, toHex(await crypto.subtle.sign("Ed25519", site.privateKey, encode(text)))];
    if (kind === "lower") {
      // The site cannot make up a seal that fits, so it takes the one next to it.
      const other = entries[place > FIRST_READING ? place - 1 : place + 1][0].split("\n").at(-1);
      const text = entries[place][0]
        .replace(/joules (\d+)/, (_, joules) => `joules ${Math.round(joules * 0.8)}`)
        .replace(/seal .*/, () => other);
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
    if (secret) Object.assign(receipt, { format: "ebb private receipt 1", proof });
    const result = secret ? await this.prover.ask("check", { receipt, gridKey }) : await check(receipt, gridKey);
    if (turn !== this.turn) return;
    this.receipt = receipt;
    if (!result.genuine) this.say(`Refused: ${result.problem}.`, false);
    else if (!secret) {
      const kept = result.kept ? "kept" : "not kept";
      this.say(`Genuine. ${changed.length} signatures and the ledger add up, and the promise was ${kept}.`, true);
    } else if (result.kept) {
      const size = (proof.bytes.length / 2).toLocaleString("en-US");
      const seconds = this.sealed.seconds.toFixed(1);
      this.say(
        `Genuine, and the promise was kept. The ${result.readings} readings are sealed and only you can see them. ` +
          `The proof has ${size} bytes and took this device ${seconds} seconds.`,
        true,
      );
    } else this.say("Genuine, but without a proof. There is none for a promise that was not kept.", true);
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
