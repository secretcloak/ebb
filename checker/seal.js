// The arithmetic of private receipts, from the library in ../seal as WebAssembly.
//
// It needs nothing from its surroundings: it gets bytes and gives back yes or no.

/** Numbers as the library wants them, with 8 bytes each. */
export const pack = (values) => {
  const out = new DataView(new ArrayBuffer(8 * values.length));
  values.forEach((value, i) => out.setBigUint64(8 * i, BigInt(value), true));
  return new Uint8Array(out.buffer);
};

/** Many short arrays of the same length as a long one. */
export const join = (parts, length) => {
  const out = new Uint8Array(parts.length * length);
  parts.forEach((part, i) => out.set(part, i * length));
  return out;
};

/** Everything in seal.wasm, given its bytes. What a function writes into an array arrives there. */
export async function loadLibrary(code) {
  const { instance } = await WebAssembly.instantiate(code, {});
  const library = instance.exports;
  return (name, ...values) => {
    const copies = [];
    const given = values.map((value) => {
      if (!(value instanceof Uint8Array)) return value;
      const at = library.ebb_seal_buffer(value.length);
      new Uint8Array(library.memory.buffer, at, value.length).set(value);
      copies.push([at, value]);
      return at;
    });
    const answer = library[name](...given);
    for (const [at, value] of copies) {
      value.set(new Uint8Array(library.memory.buffer, at, value.length));
      library.ebb_seal_free(at, value.length);
    }
    return answer;
  };
}

export const random = () => crypto.getRandomValues(new Uint8Array(32));
export const packLimits = (limits) => pack(limits.flatMap(({ from, to, joules }) => [from, to, joules]));

/** `code` holds the bytes of seal.wasm. */
export async function loadSeals(code) {
  const call = await loadLibrary(code);
  return {
    // Whether the proof shows that every limit was kept.
    holds(context, seals, limits, proof) {
      const all = packLimits(limits);
      const sealed = join(seals, 32);
      return (
        call(
          "ebb_seal_verify",
          context,
          context.length,
          sealed,
          seals.length,
          all,
          limits.length,
          proof,
          proof.length,
          random(),
        ) === 1
      );
    },

    // Whether the sealed readings add up to this energy.
    adds(seals, joules, secret) {
      const sum = new Uint8Array(40);
      sum.set(pack([joules]));
      sum.set(secret, 8);
      return call("ebb_seal_check_sum", join(seals, 32), seals.length, sum) === 1;
    },
  };
}
