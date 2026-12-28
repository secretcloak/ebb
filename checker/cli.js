#!/usr/bin/env node
import { readFile } from "node:fs/promises";
import { check } from "./check.js";
import { loadSeals } from "./seal.js";

const [file, option, gridKey] = process.argv.slice(2);
if (!file || option !== "--grid-key" || !gridKey) {
  console.error("Usage: node cli.js receipt.json --grid-key <public key of the grid operator>");
  process.exit(2);
}

const kilowatts = (watts) => `${(watts / 1000).toFixed(1)} kW`;

let receipt;
try {
  receipt = JSON.parse(await readFile(file, "utf8"));
} catch (error) {
  console.error(`Cannot read ${file}: ${error.message}`);
  process.exit(2);
}
const isPrivate = receipt?.format === "ebb private receipt 1";
const seals = isPrivate
  ? await loadSeals(await readFile(new URL("seal.wasm", import.meta.url)))
  : undefined;
const result = await check(receipt, gridKey, seals);
if (!result.genuine) {
  console.log(`NOT GENUINE: ${result.problem}.`);
  process.exit(1);
}
const { promise } = result;
console.log(`Genuine: every signature, ${isPrivate ? "seal" : "reading"} and ledger entry adds up.`);
console.log(`Meter:    ${promise.meter}`);
console.log(
  `Promised: at most ${kilowatts(promise.watts)} for ${promise.seconds / 60} minutes ` +
    `from ${new Date(promise.start * 1000).toISOString()}`,
);
if (isPrivate) {
  console.log(
    `Measured: ${result.readings} readings that only the site can see` +
      (result.average === null ? "" : `, ${kilowatts(result.average)} on average`),
  );
} else {
  console.log(
    `Measured: ${kilowatts(result.highestInterval)} in the highest five minutes, ` +
      `${kilowatts(result.average)} on average, from ${result.readings} readings`,
  );
}
if (result.reachedAfter !== null) console.log(`Reached:  within ${result.reachedAfter} seconds`);
else if (!isPrivate) console.log("Reached:  never");
if (result.kept) console.log(isPrivate ? "KEPT, and proved without showing a reading" : "KEPT");
else console.log(isPrivate ? "NOT PROVED: the site does not show that it kept its promise" : "NOT KEPT");
process.exit(result.kept ? 0 : 3);
