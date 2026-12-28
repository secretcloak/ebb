// Checks an Ebb receipt without trusting the data center that wrote it.
//
// Needs Node 20 or a current browser, and nothing but their built-in cryptography.
// It shares no code with the rest of Ebb. The only thing it takes on trust is the public key of the
// grid operator. Everything else follows from that key:
//
//   the operator's call   names the promise and the state of the ledger that the operator saw
//   the promise           names the keys of the site and of the meter
//   the meter's readings  are signed one by one and numbered without gaps
//   the ledger            is a Merkle tree (RFC 6962), so nothing before the call can have changed
//
// A private receipt has seals instead of readings, and one proof about them. Only the arithmetic of
// that proof is done by a library, see seal.js.

const RESPONSE_SECONDS = 60;
const INTERVAL_SECONDS = 300;

const number = /^(0|[1-9]\d{0,14})$/;
const hash = /^[0-9a-f]{64}$/;
const signature = /^[0-9a-f]{128}$/;

const FIELDS = {
  promise: {
    site: hash,
    meter: hash,
    made: number,
    start: number,
    seconds: number,
    watts: number,
    usual: number,
  },
  call: { promise: hash, at: number, size: number, root: hash },
  reading: { number, start: number, seconds: number, joules: number },
  sealed: { number, start: number, seconds: number, seal: hash },
  checkpoint: { size: number, root: hash },
};

export class Refused extends Error {}

function demand(condition, message) {
  if (!condition) throw new Refused(message);
}

const encode = (text) => new TextEncoder().encode(text);
const toHex = (bytes) => Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
const fromHex = (text) => Uint8Array.from(text.match(/../g) ?? [], (pair) => parseInt(pair, 16));

async function sha256(...parts) {
  const all = new Uint8Array(parts.reduce((sum, part) => sum + part.length, 0));
  let at = 0;
  for (const part of parts) {
    all.set(part, at);
    at += part.length;
  }
  return new Uint8Array(await crypto.subtle.digest("SHA-256", all));
}

// A statement has one spelling: these fields, in this order, with nothing before, between or after.
function parse(entry) {
  demand(
    Array.isArray(entry) && entry.length === 2 && entry.every((part) => typeof part === "string"),
    "an entry is not a text with a signature",
  );
  const [text, signed] = entry;
  demand(signature.test(signed), "a signature is malformed");
  const lines = text.split("\n");
  const kind = /^ebb ([a-z]+) 1$/.exec(lines[0])?.[1];
  demand(kind && Object.hasOwn(FIELDS, kind), "a statement is of an unknown kind");
  const rules = Object.entries(FIELDS[kind]);
  demand(lines.length === rules.length + 1, `a ${kind} has missing or extra lines`);
  const statement = { kind, text, signed };
  rules.forEach(([name, rule], i) => {
    const line = lines[i + 1];
    const value = line.slice(name.length + 1);
    demand(line.startsWith(`${name} `) && rule.test(value), `a ${kind} has a malformed ${name}`);
    statement[name] = rule === number ? Number(value) : value;
  });
  return statement;
}

const keys = new Map();

async function signedBy(statement, publicKey) {
  if (!keys.has(publicKey)) {
    keys.set(publicKey, crypto.subtle.importKey("raw", fromHex(publicKey), "Ed25519", false, ["verify"]));
  }
  const key = await keys.get(publicKey).catch(() => null);
  if (!key) return false;
  return crypto.subtle.verify("Ed25519", key, fromHex(statement.signed), encode(statement.text));
}

export class Tree {
  constructor(size = 0, parts = []) {
    this.size = size;
    this.parts = [...parts];
  }

  async append(leaf) {
    let node = await sha256(Uint8Array.of(0), leaf);
    for (let size = this.size; size % 2 === 1; size = (size - 1) / 2) {
      node = await sha256(Uint8Array.of(1), this.parts.pop(), node);
    }
    this.parts.push(node);
    this.size += 1;
  }

  async root() {
    if (this.parts.length === 0) return toHex(await sha256());
    let node = this.parts.at(-1);
    for (const part of this.parts.slice(0, -1).reverse()) {
      node = await sha256(Uint8Array.of(1), part, node);
    }
    return toHex(node);
  }
}

function countOnes(size) {
  let ones = 0;
  for (; size > 0; size = Math.floor(size / 2)) ones += size % 2;
  return ones;
}

// Follows the chain of trust from the operator's key to the readings of the event.
async function openReceipt(receipt, gridKey) {
  const kind = { "ebb receipt 1": "reading", "ebb private receipt 1": "sealed" }[receipt?.format];
  demand(kind, "this is not an Ebb receipt");
  const { first, call: callAt, before, entries } = receipt;
  demand(Number.isSafeInteger(first) && first >= 0, "the place in the ledger is malformed");
  demand(
    Array.isArray(before) && before.length === countOnes(first) && before.every((h) => hash.test(h)),
    "the summary of the earlier ledger is malformed",
  );
  demand(Array.isArray(entries), "there are no entries");
  const statements = entries.map(parse);
  const promise = statements[0];
  demand(promise?.kind === "promise", "the receipt does not begin with a promise");
  demand(Number.isSafeInteger(callAt), "the place of the call is malformed");
  const call = statements[callAt - first];
  demand(call?.kind === "call", "there is no call by the grid operator");
  demand(await signedBy(call, gridKey), "the call was not signed by the grid operator");
  demand(
    call.promise === toHex(await sha256(encode(promise.text))),
    "the grid operator called on a different promise",
  );

  const signers = { promise: promise.site, [kind]: promise.meter, call: gridKey };
  const tree = new Tree(first, before.map(fromHex));
  for (const [i, statement] of statements.entries()) {
    const place = first + i;
    if (statement.kind === "call") {
      demand(statement.size === place, "a call is not where the grid operator placed it");
      demand(
        (await tree.root()) === statement.root,
        "the ledger was changed after the grid operator saw it",
      );
    }
    const signer = signers[statement.kind];
    demand(signer, `a ${statement.kind} does not belong at place ${place}`);
    demand(
      await signedBy(statement, signer),
      statement.kind === kind
        ? `reading number ${statement.number} does not match its signature`
        : `the ${statement.kind} at place ${place} does not match its signature`,
    );
    await tree.append(encode(`${statement.text}\n${statement.signed}`));
  }
  const end = parse(receipt.checkpoint);
  demand(end.kind === "checkpoint", "the ledger has no closing checkpoint");
  demand(await signedBy(end, promise.site), "the closing checkpoint was not signed by the site");
  demand(
    end.size === tree.size && end.root === (await tree.root()),
    "the entries do not add up to the closing checkpoint",
  );
  return { promise, call, readings: statements.filter((s) => s.kind === kind) };
}

function readingsOfEvent({ promise, call, readings }) {
  demand(promise.made <= call.at && call.at <= promise.start, "the call came too early or too late");
  readings.forEach((reading, i) => {
    demand(reading.seconds > 0, "a reading covers no time");
    if (i === 0) return;
    const last = readings[i - 1];
    demand(
      reading.number === last.number + 1 && reading.start === last.start + last.seconds,
      `a reading is missing or out of order after number ${last.number}`,
    );
  });
  const end = promise.start + promise.seconds;
  const during = readings.filter((r) => r.start < end && r.start + r.seconds > promise.start);
  demand(
    during.length > 0 &&
      during[0].start === promise.start &&
      during.at(-1).start + during.at(-1).seconds === end,
    "the readings do not cover the whole event",
  );
  return during;
}

// The rule: at or below the promised level within a minute, and in every five minutes after that.
// This lists those five minutes, each as the shortest run of readings that covers them.
function intervals(start, readings) {
  const found = [];
  let from = readings.findIndex((r) => r.start >= start + RESPONSE_SECONDS);
  for (let to = from; from >= 0 && to < readings.length; to += 1) {
    const end = readings[to].start + readings[to].seconds;
    while (end - readings[from].start - readings[from].seconds >= INTERVAL_SECONDS) from += 1;
    const seconds = end - readings[from].start;
    if (seconds >= INTERVAL_SECONDS) found.push({ from, to: to + 1, seconds });
  }
  demand(found.length > 0, "the event is too short to judge");
  return found;
}

/** What a private receipt has to prove: energies that these runs of readings do not exceed. */
export function limitsOf({ watts, start }, readings, reached) {
  const first = { from: reached, to: reached + 1, seconds: readings[reached].seconds };
  return [first, ...intervals(start, readings)].map(({ from, to, seconds }) => ({
    from,
    to,
    joules: watts * seconds,
  }));
}

const secondsUntilEnd = (reading, start) => reading.start + reading.seconds - start;

function judge({ watts, start }, readings) {
  const reached = readings.find((r) => r.joules <= watts * r.seconds);
  const reachedAfter = reached ? secondsUntilEnd(reached, start) : null;
  const sums = [0];
  for (const reading of readings) sums.push(sums.at(-1) + reading.joules);
  const highest = Math.max(
    ...intervals(start, readings).map(({ from, to, seconds }) => (sums[to] - sums[from]) / seconds),
  );
  const energy = readings.reduce((sum, r) => sum + r.joules, 0);
  const seconds = readings.reduce((sum, r) => sum + r.seconds, 0);
  return {
    kept: reachedAfter !== null && reachedAfter <= RESPONSE_SECONDS && highest <= watts,
    reachedAfter,
    highestInterval: highest,
    average: energy / seconds,
  };
}

// The same rule for readings that nobody but the site can see. It has to name a reading of the first
// minute that is low enough, and prove that this one and every five minutes stay below the level.
function judgeSealed({ promise, call }, readings, { proof, energy }, seals) {
  demand(seals, "a private receipt can only be checked with seal.wasm");
  const sealed = readings.map((r) => fromHex(r.seal));
  let average = null;
  if (energy !== undefined) {
    demand(
      Number.isSafeInteger(energy?.joules) && energy.joules >= 0 && hash.test(energy.secret),
      "the energy of the event is malformed",
    );
    demand(
      seals.adds(sealed, energy.joules, fromHex(energy.secret)),
      "the sealed readings do not add up to the energy that the site shows",
    );
    average = energy.joules / promise.seconds;
  }
  const result = { private: true, kept: false, reachedAfter: null, highestInterval: null, average };
  if (proof === undefined) return result;
  demand(
    Number.isSafeInteger(proof?.reached) && proof.reached >= 0 && proof.reached < readings.length,
    "the proof does not say when the level was reached",
  );
  demand(typeof proof.bytes === "string" && /^([0-9a-f]{2})+$/.test(proof.bytes), "the proof is malformed");
  const first = readings[proof.reached];
  const limits = limitsOf(promise, readings, proof.reached);
  demand(
    seals.holds(encode(call.text), sealed, limits, fromHex(proof.bytes)),
    "the proof does not hold for these sealed readings",
  );
  result.reachedAfter = secondsUntilEnd(first, promise.start);
  result.kept = result.reachedAfter <= RESPONSE_SECONDS;
  return result;
}

/**
 * Checks a receipt against the grid operator's public key (64 hexadecimal digits).
 *
 * A private receipt also needs `seals`, which `loadSeals` in seal.js makes. The site can only prove
 * that a promise was kept, so `kept` is false if it does not.
 *
 * Returns `{ genuine: false, problem }` if anything does not add up. Otherwise the evidence is
 * genuine, and `kept` says whether the promise was.
 */
export async function check(receipt, gridKey, seals) {
  try {
    demand(hash.test(gridKey), "the grid operator's key is malformed");
    const opened = await openReceipt(receipt, gridKey);
    const readings = readingsOfEvent(opened);
    const { made, start, seconds, watts, usual, site, meter } = opened.promise;
    return {
      genuine: true,
      ...(receipt.format === "ebb receipt 1"
        ? judge(opened.promise, readings)
        : judgeSealed(opened, readings, receipt, seals)),
      promise: { made, start, seconds, watts, usual, site, meter },
      readings: readings.length,
    };
  } catch (error) {
    if (error instanceof Refused) return { genuine: false, problem: error.message };
    throw error;
  }
}
