// Tries to cheat with private receipts, and counts how often the checker notices.
//
//     python experiments/receipts.py ... build/receipts --private
//     node experiments/tamper_private.js build/receipts
//
// As in tamper.js, the cheat knows the site's key but not those of the meter and the grid operator.
// It also knows every reading, because the site does.
import { readFile, readdir } from "node:fs/promises";
import { join } from "node:path";
import { check } from "../checker/check.js";
import { loadSeals } from "../checker/seal.js";
import { GRID, SITE, kindOf, publicKey, rebuild, signed } from "../checker/tests/forge.js";

const PLACES = 32; // Bytes to change in each proof, evenly spread.
const seals = await loadSeals(await readFile(new URL("../checker/seal.wasm", import.meta.url)));
const folder = process.argv[2];
const read = async (name) => JSON.parse(await readFile(join(folder, name), "utf8"));
const names = await readdir(folder);
const honest = await Promise.all(names.filter((name) => name.endsWith(".private.json")).map(read));
const lies = await Promise.all(names.filter((name) => name.endsWith(".lie.json")).map(read));

const sealOf = ([text]) => /seal ([0-9a-f]+)/.exec(text)[1];
const withSeal = ([text], seal) => signed(text.replace(/seal .*/, `seal ${seal}`), SITE);
const RECORDS = {
  "Take the seal of the next reading and sign it as the site": (entries, i) =>
    entries.with(i, withSeal(entries[i], sealOf(entries[i + 1]))),
  "Leave a reading out": (entries, i) => entries.toSpliced(i, 1),
  "Put the next reading in its place": (entries, i) => entries.with(i, entries[i + 1]),
  "Swap a reading with the next one": (entries, i) => entries.with(i, entries[i + 1]).with(i + 1, entries[i]),
};

const tried = new Map();
async function cheat(name, receipt) {
  const result = await check(receipt, publicKey(GRID), seals);
  const count = tried.get(name) ?? { all: 0, noticed: 0 };
  tried.set(name, count);
  count.all += 1;
  count.noticed += !result.genuine;
}

let proved = 0;
for (const [n, receipt] of honest.entries()) {
  const result = await check(receipt, publicKey(GRID), seals);
  if (!result.genuine) throw new Error(`receipt ${n} is not genuine: ${result.problem}`);
  proved += result.kept;
  const end = result.promise.start + result.promise.seconds;
  for (const [i, entry] of receipt.entries.entries()) {
    if (kindOf(entry) !== "sealed" || Number(/start (\d+)/.exec(entry[0])[1]) >= end) continue;
    for (const [name, change] of Object.entries(RECORDS)) {
      await cheat(name, await rebuild(receipt, change(receipt.entries, i)));
    }
  }
  const { proof, energy } = receipt;
  await cheat("Show an energy that is 1 joule lower", {
    ...receipt,
    energy: { ...energy, joules: energy.joules - 1 },
  });
  if (!proof) continue;
  const proofBytes = Buffer.from(proof.bytes, "hex");
  for (let place = 0; place < PLACES; place += 1) {
    const changed = Buffer.from(proofBytes);
    changed[Math.floor((place * changed.length) / PLACES)] ^= 1;
    const bytes = changed.toString("hex");
    await cheat("Change one bit of the proof", { ...receipt, proof: { ...proof, bytes } });
  }
  const other = honest.find((one) => one.proof && one !== receipt);
  if (other) await cheat("Use the proof of another event", { ...receipt, proof: other.proof });
}
for (const lie of lies) await cheat("Prove a broken promise with made-up readings", lie);

console.log(`${honest.length} genuine private receipts, ${proved} promises proved\n`);
console.log("| Cheat | Tried | Noticed |\n| --- | ---: | ---: |");
for (const [name, { all, noticed }] of tried) console.log(`| ${name} | ${all} | ${noticed} |`);
