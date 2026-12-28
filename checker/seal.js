// The arithmetic of private receipts, from the library in ../seal as WebAssembly.
//
// It needs nothing from its surroundings: it gets bytes and gives back yes or no.

const bigNumbers = (values) => {
  const out = new DataView(new ArrayBuffer(8 * values.length));
  values.forEach((value, i) => out.setBigUint64(8 * i, BigInt(value), true));
  return new Uint8Array(out.buffer);
};

const join = (parts, length) => {
  const out = new Uint8Array(parts.length * length);
  parts.forEach((part, i) => out.set(part, i * length));
  return out;
};

/** `code` holds the bytes of seal.wasm. */
export async function loadSeals(code) {
  const { instance } = await WebAssembly.instantiate(code, {});
  const library = instance.exports;

  // Copies every array into the memory of the library, and frees it afterwards.
  function call(name, ...values) {
    const copies = [];
    const given = values.map((value) => {
      if (!(value instanceof Uint8Array)) return value;
      const at = library.ebb_seal_buffer(value.length);
      new Uint8Array(library.memory.buffer, at, value.length).set(value);
      copies.push([at, value.length]);
      return at;
    });
    const answer = library[name](...given);
    for (const [at, length] of copies) library.ebb_seal_free(at, length);
    return answer;
  }

  const random = () => crypto.getRandomValues(new Uint8Array(32));

  return {
    // Whether the proof shows that every limit was kept.
    holds(context, seals, limits, proof) {
      const all = bigNumbers(limits.flatMap(({ from, to, joules }) => [from, to, joules]));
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
      sum.set(bigNumbers([joules]));
      sum.set(secret, 8);
      return call("ebb_seal_check_sum", join(seals, 32), seals.length, sum) === 1;
    },
  };
}
