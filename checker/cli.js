#!/usr/bin/env node
import { readFile } from "node:fs/promises";
import { check } from "./check.js";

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
const result = await check(receipt, gridKey);
if (!result.genuine) {
  console.log(`NOT GENUINE: ${result.problem}.`);
  process.exit(1);
}
const { promise } = result;
console.log("Genuine: every signature, reading and ledger entry adds up.");
console.log(`Meter:    ${promise.meter}`);
console.log(
  `Promised: at most ${kilowatts(promise.watts)} for ${promise.seconds / 60} minutes ` +
    `from ${new Date(promise.start * 1000).toISOString()}`,
);
console.log(
  `Measured: ${kilowatts(result.highestInterval)} in the highest five minutes, ` +
    `${kilowatts(result.average)} on average, from ${result.readings} readings`,
);
console.log(
  result.reachedAfter === null
    ? "Reached:  never"
    : `Reached:  within ${result.reachedAfter} seconds`,
);
console.log(result.kept ? "KEPT" : "NOT KEPT");
process.exit(result.kept ? 0 : 3);
