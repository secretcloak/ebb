// The receipts come from sample.py.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { Tree, check } from "../check.js";
import { GRID, METER, SITE, kindOf, publicKey, rebuild, signed } from "./forge.js";

const GRID_KEY = publicKey(GRID);

const load = async (name) =>
  JSON.parse(await readFile(new URL(`${name}.json`, import.meta.url), "utf8"));

async function refused(receipt, about) {
  const result = await check(receipt, GRID_KEY);
  assert.equal(result.genuine, false, `accepted: ${about}`);
  return result.problem;
}

test("a genuine receipt says whether the promise was kept", async () => {
  const kept = await check(await load("kept"), GRID_KEY);
  assert.deepEqual(
    [kept.genuine, kept.kept, kept.reachedAfter, kept.highestInterval, kept.readings],
    [true, true, 30, 390_000, 60],
  );
  const late = await check(await load("late"), GRID_KEY);
  assert.deepEqual([late.genuine, late.kept, late.reachedAfter], [true, false, 70]);
  const broken = await check(await load("broken"), GRID_KEY);
  assert.deepEqual([broken.genuine, broken.kept, broken.highestInterval], [true, false, 410_000]);
});

test("the tree agrees with the published test vectors of RFC 6962 logs", async () => {
  const leaves = ["", "00", "10", "2021", "3031", "40414243"].map((h) => Buffer.from(h, "hex"));
  const tree = new Tree();
  for (const leaf of leaves) await tree.append(leaf);
  assert.equal(
    await tree.root(),
    "76e67dadbcdf1e10e1b74ddc608abd2f98dfb16fbce75277b5232a127f2087ef",
  );
});

test("changing any field or signature of any entry is noticed", async () => {
  const receipt = await load("kept");
  for (const [i, [text, signature]] of receipt.entries.entries()) {
    const lines = text.split("\n");
    for (const [j, line] of lines.entries()) {
      const changed = line.replace(/.$/, (c) => (c === "1" ? "2" : "1"));
      const entries = receipt.entries.with(i, [lines.with(j, changed).join("\n"), signature]);
      await refused({ ...receipt, entries }, `entry ${i}, ${line}`);
      await refused(await rebuild(receipt, entries), `rebuilt with entry ${i}, ${line}`);
    }
    const other = signature.replace(/^./, (c) => (c === "1" ? "2" : "1"));
    await refused({ ...receipt, entries: receipt.entries.with(i, [text, other]) }, `signature ${i}`);
  }
});

test("a site that rebuilds the ledger cannot drop, repeat or swap readings", async () => {
  const receipt = await load("broken");
  const { entries } = receipt;
  for (const [i, entry] of entries.entries()) {
    const without = entries.toSpliced(i, 1);
    if (i < entries.length - 1) await refused(await rebuild(receipt, without), `without ${i}`);
    await refused(await rebuild(receipt, entries.toSpliced(i, 0, entry)), `${i} twice`);
    if (i > 0) {
      const swapped = entries.with(i, entries[i - 1]).with(i - 1, entry);
      await refused(await rebuild(receipt, swapped), `${i} swapped`);
    }
  }
});

test("a site cannot sign readings itself or change the promise afterwards", async () => {
  const receipt = await load("broken");
  const lower = receipt.entries.map((entry) =>
    kindOf(entry) === "reading" ? signed(entry[0].replace(/joules .*/, "joules 1"), SITE) : entry,
  );
  assert.match(await refused(await rebuild(receipt, lower)), /does not match its signature/);

  const [promise] = receipt.entries;
  const easier = signed(promise[0].replace("watts 400000", "watts 450000"), SITE);
  const changed = await rebuild(receipt, receipt.entries.with(0, easier));
  assert.match(await refused(changed), /different promise/);

  const ownMeter = signed(promise[0].replace(publicKey(METER), publicKey(SITE)), SITE);
  assert.match(
    await refused(await rebuild(receipt, lower.with(0, ownMeter))),
    /different promise/,
  );
});

test("the operator's call fixes everything that came before it", async () => {
  const receipt = await load("kept");
  const early = receipt.entries.findIndex((entry) => kindOf(entry) === "reading");
  const genuine = receipt.entries[early][0];
  const resigned = signed(genuine.replace(/joules .*/, "joules 7"), METER);
  const changed = await rebuild(receipt, receipt.entries.with(early, resigned));
  assert.match(await refused(changed), /after the grid operator saw it/);

  const before = receipt.before.with(0, "00".repeat(32));
  assert.match(
    await refused(await rebuild({ ...receipt, before }, receipt.entries)),
    /after the grid operator saw it/,
  );
});

test("a receipt called by someone else is refused", async () => {
  const receipt = await load("kept");
  const result = await check(receipt, publicKey(SITE));
  assert.match(result.problem, /not signed by the grid operator/);
  assert.equal((await check(receipt, "nonsense")).genuine, false);
});

test("an event that is cut short is refused", async () => {
  const receipt = await load("kept");
  for (const missing of [2, 10, 60]) {
    const shorter = await rebuild(receipt, receipt.entries.slice(0, -missing));
    assert.match(await refused(shorter), /do not cover the whole event/);
  }
});

test("nonsense is refused rather than crashing", async () => {
  const receipt = await load("kept");
  for (const name of Object.keys(receipt)) {
    for (const value of [null, undefined, -1, 1.5, "x", [], [null], {}, [["a", "b"]], [[1, 2]]]) {
      await refused({ ...receipt, [name]: value }, `${name} = ${JSON.stringify(value)}`);
    }
  }
  for (const value of [null, undefined, 3, "x", []]) await refused(value, String(value));
});
