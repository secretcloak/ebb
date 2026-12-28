// The signed records of an emergency. In a real data center the keys live in three places.
import { Tree } from "./check.js";

export const READING_SECONDS = 10;
export const encode = (text) => new TextEncoder().encode(text);
export const toHex = (buffer) => Array.from(new Uint8Array(buffer), (b) => b.toString(16).padStart(2, "0")).join("");

async function newKey() {
  const { privateKey, publicKey } = await crypto.subtle.generateKey("Ed25519", true, ["sign", "verify"]);
  return { privateKey, name: toHex(await crypto.subtle.exportKey("raw", publicKey)) };
}

export async function sign(key, kind, fields) {
  const text = [`ebb ${kind} 1`, ...Object.entries(fields).map(([name, value]) => `${name} ${value}`)].join("\n");
  return [text, toHex(await crypto.subtle.sign("Ed25519", key.privateKey, encode(text)))];
}

// In a real data center these keys live in three places. Here one page plays all three parts.
export async function record({ start, target, usual, joules }) {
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
  return { site, meter, gridKey: grid.name, entries: [promise, call, ...readings] };
}

// The site may always rebuild its own ledger, so every forgery gets a fresh root and signature.
export async function close(entries, site) {
  const tree = new Tree();
  for (const entry of entries) await tree.append(encode(entry.join("\n")));
  const checkpoint = await sign(site, "checkpoint", { size: tree.size, root: await tree.root() });
  return { format: "ebb receipt 1", first: 0, before: [], call: 1, entries, checkpoint };
}
