// Seals the readings of an emergency and proves that they kept the promise, away from the page
// because the proof takes seconds. It also checks private receipts, for the same reason.
import { check, limitsOf } from "./check.js";
import { READING_SECONDS, encode, sign, toHex } from "./records.js";
import { join, loadLibrary, loadSeals, pack, packLimits, random } from "./seal.js";

const RESPONSE_SECONDS = 60;
const MOST_BYTES = 4096; // Of a proof.

const code = fetch(new URL("./seal.wasm", import.meta.url)).then((response) => {
  if (!response.ok) throw new Error(`seal.wasm answered ${response.status}`);
  return response.arrayBuffer();
});
const loaded = code.then((bytes) => Promise.all([loadLibrary(bytes), loadSeals(bytes)]));

async function prove({ entries, meter, start, watts, joules }) {
  const [library] = await loaded;
  const [promise, call] = entries;
  const openings = joules.map((energy) => Uint8Array.of(...pack([energy]), ...random()));
  const sealed = openings.map((opening) => {
    const seal = new Uint8Array(32);
    library("ebb_seal", opening, seal);
    return seal;
  });
  const readings = joules.map((_, i) => ({ start: start + i * READING_SECONDS, seconds: READING_SECONDS }));
  const signed = await Promise.all(
    sealed.map((seal, number) => sign(meter, "sealed", { number, ...readings[number], seal: toHex(seal) })),
  );
  const answer = { entries: [promise, call, ...signed], proof: undefined };
  const reached = joules.findIndex((energy) => energy <= watts * READING_SECONDS);
  if (reached < 0 || (reached + 1) * READING_SECONDS > RESPONSE_SECONDS) return answer;
  const limits = limitsOf({ start, watts }, readings, reached);
  const context = encode(call[0]);
  const out = new Uint8Array(MOST_BYTES);
  const length = library(
    "ebb_seal_prove",
    context,
    context.length,
    join(openings, 40),
    openings.length,
    packLimits(limits),
    limits.length,
    random(),
    out,
    MOST_BYTES,
  );
  if (length > 0) answer.proof = { reached, bytes: toHex(out.subarray(0, length)) };
  return answer;
}

const jobs = {
  prove,
  check: async ({ receipt, gridKey }) => check(receipt, gridKey, (await loaded)[1]),
};

onmessage = async ({ data: { id, job, ...given } }) => {
  try {
    postMessage({ id, answer: await jobs[job](given) });
  } catch (error) {
    postMessage({ id, problem: String(error) });
  }
};
