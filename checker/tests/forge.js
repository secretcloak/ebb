// What a dishonest site could try. Used by the tests and by experiments/tamper.js.
import { createPrivateKey, createPublicKey, sign } from "node:crypto";
import { Tree } from "../check.js";

/** A test key: the same byte 32 times, as in sample.py. */
export const key = (byte) =>
  createPrivateKey({
    key: Buffer.concat([Buffer.from("302e020100300506032b657004220420", "hex"), Buffer.alloc(32, byte)]),
    format: "der",
    type: "pkcs8",
  });

export const publicKey = (k) =>
  createPublicKey(k).export({ format: "der", type: "spki" }).subarray(-32).toString("hex");

export const [SITE, METER, GRID] = [1, 2, 3].map(key);

export const signed = (text, k) => [text, sign(null, Buffer.from(text), k).toString("hex")];

export const kindOf = ([text]) => text.split(" ")[1];

/** Changes the entries, then rebuilds the tree over them and signs its new root as the site. */
export async function rebuild(receipt, entries) {
  const tree = new Tree(receipt.first, receipt.before.map((h) => Buffer.from(h, "hex")));
  for (const entry of entries) await tree.append(Buffer.from(entry.join("\n")));
  const text = `ebb checkpoint 1\nsize ${tree.size}\nroot ${await tree.root()}`;
  return { ...receipt, entries, checkpoint: signed(text, SITE) };
}
