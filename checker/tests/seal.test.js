// Private receipts: seals instead of readings, and a proof about them. They come from sample.py.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { check } from "../check.js";
import { loadSeals } from "../seal.js";
import { GRID, METER, SITE, kindOf, publicKey, rebuild, signed } from "./forge.js";

const GRID_KEY = publicKey(GRID);
const seals = await loadSeals(await readFile(new URL("../seal.wasm", import.meta.url)));

const load = async (name) =>
  JSON.parse(await readFile(new URL(`private-${name}.json`, import.meta.url), "utf8"));

async function refused(receipt, about) {
  const result = await check(receipt, GRID_KEY, seals);
  assert.equal(result.genuine, false, `accepted: ${about}`);
  return result.problem;
}

test("a private receipt proves that the promise was kept, and shows no reading", async () => {
  const receipt = await load("kept");
  const { genuine, kept, reachedAfter, readings, average, highestInterval } = await check(
    receipt,
    GRID_KEY,
    seals,
  );
  assert.deepEqual([genuine, kept, reachedAfter, readings], [true, true, 30, 60]);
  assert.deepEqual([average, highestInterval], [null, null]);
  assert.equal(JSON.stringify(receipt).includes("joules"), false);
  assert.equal(receipt.proof.bytes.length / 2 < 1000, true);
});

test("the energy of the whole event can be shown, and only the true one", async () => {
  const receipt = await load("energy");
  const result = await check(receipt, GRID_KEY, seals);
  assert.deepEqual([result.kept, Math.round(result.average)], [true, 392_000]);
  const { joules, secret } = receipt.energy;
  for (const energy of [
    { joules: joules - 1, secret },
    { joules, secret: secret.replace(/^./, (c) => (c === "1" ? "2" : "1")) },
    { joules: -1, secret },
    { joules, secret: "ff".repeat(32) },
    { joules },
    null,
  ]) {
    assert.match(await refused({ ...receipt, energy }, "energy"), /energy/);
  }
});

test("a site that broke its promise has nothing to show for it", async () => {
  const broken = await load("broken");
  const result = await check(broken, GRID_KEY, seals);
  assert.deepEqual([result.genuine, result.kept, result.reachedAfter], [true, false, null]);

  // The proof of a kept promise does not help, although the first readings are the same.
  const { proof } = await load("kept");
  assert.match(await refused({ ...broken, proof }, "borrowed proof"), /proof does not hold/);
});

test("no part of a proof can be changed", async () => {
  const receipt = await load("kept");
  const { bytes, reached } = receipt.proof;
  for (let i = 0; i < bytes.length; i += 101) {
    const changed = bytes.slice(0, i) + (bytes[i] === "1" ? "2" : "1") + bytes.slice(i + 1);
    await refused({ ...receipt, proof: { reached, bytes: changed } }, `byte ${i / 2}`);
  }
  for (const other of [reached - 1, reached + 1, 60, -1, 0.5, "2", undefined]) {
    await refused({ ...receipt, proof: { reached: other, bytes } }, `reached ${other}`);
  }
  for (const other of ["", "0", "xx", bytes.slice(64), bytes + bytes, 7, null]) {
    await refused({ ...receipt, proof: { reached, bytes: other } }, "malformed");
  }
  await refused({ ...receipt, proof: null }, "no proof");
});

test("a site cannot make its own seals, or swap those of the meter", async () => {
  const receipt = await load("kept");
  const at = receipt.entries.findLastIndex((entry) => kindOf(entry) === "sealed");
  const [text] = receipt.entries[at];
  const other = text.replace(/seal .*/, receipt.entries[at - 1][0].match(/seal .*/)[0]);
  const forged = await rebuild(receipt, receipt.entries.with(at, signed(other, SITE)));
  assert.match(await refused(forged), /does not match its signature/);
  // Even a meter that changes its mind would need another proof.
  const resigned = await rebuild(receipt, receipt.entries.with(at, signed(other, METER)));
  assert.match(await refused(resigned), /proof does not hold/);

  const plain = signed(text.replace("ebb sealed", "ebb reading").replace(/seal .*/, "joules 1"), METER);
  assert.match(
    await refused(await rebuild(receipt, receipt.entries.with(at, plain))),
    /does not belong/,
  );
});

test("without the library a private receipt is not accepted", async () => {
  const result = await check(await load("kept"), GRID_KEY);
  assert.match(result.problem, /seal.wasm/);
});
