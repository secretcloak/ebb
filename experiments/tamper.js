// Tries to cheat with every reading of every receipt, and counts how often the checker notices.
//
//     node experiments/tamper.js build/receipts/*.json
//
// The cheat knows the site's key, so it can rebuild the ledger and sign it again after each change.
// It does not know the keys of the meter and the grid operator.
import { readFile } from "node:fs/promises";
import { check } from "../checker/check.js";
import { GRID, SITE, kindOf, publicKey, rebuild, signed } from "../checker/tests/forge.js";

const lower = (text) => text.replace(/joules (\d+)/, (_, j) => `joules ${Math.floor(j * 0.9)}`);
const least = (text) => text.replace(/joules (\d+)/, (_, j) => `joules ${j - 1}`);

const CHEATS = {
  "Lower a reading by 1 joule": (entries, i) => entries.with(i, [least(entries[i][0]), entries[i][1]]),
  "Lower it by 10% and sign it as the site": (entries, i) =>
    entries.with(i, signed(lower(entries[i][0]), SITE)),
  "Leave it out": (entries, i) => entries.toSpliced(i, 1),
  "Put the reading before it in its place": (entries, i) => entries.with(i, entries[i - 1]),
  "Swap it with the next one": (entries, i) =>
    entries.with(i, entries[i + 1]).with(i + 1, entries[i]),
};

const tried = Object.fromEntries(Object.keys(CHEATS).map((name) => [name, [0, 0]]));
let kept = 0;
const files = process.argv.slice(2);
for (const file of files) {
  const receipt = JSON.parse(await readFile(file, "utf8"));
  const honest = await check(receipt, publicKey(GRID));
  if (!honest.genuine) throw new Error(`${file} is not genuine: ${honest.problem}`);
  kept += honest.kept;
  const end = honest.promise.start + honest.promise.seconds;
  for (const [i, entry] of receipt.entries.entries()) {
    if (kindOf(entry) !== "reading" || Number(/start (\d+)/.exec(entry[0])[1]) >= end) continue;
    for (const [name, cheat] of Object.entries(CHEATS)) {
      const result = await check(await rebuild(receipt, cheat(receipt.entries, i)), publicKey(GRID));
      tried[name][0] += 1;
      tried[name][1] += !result.genuine;
    }
  }
}
console.log(`${files.length} genuine receipts, ${kept} promises kept\n`);
console.log("| Cheat, tried with every reading | Tried | Noticed |\n| --- | ---: | ---: |");
for (const [name, [all, noticed]] of Object.entries(tried)) {
  console.log(`| ${name} | ${all} | ${noticed} |`);
}
