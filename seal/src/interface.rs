//! The same functions for other languages: Python loads the library, and a browser its
//! WebAssembly version. Everything goes through buffers of plain bytes.

use crate::{check_sum, open_sum, prove, seal, verify, Limit, Opening, Seal};
use core::slice;
use rand_core::{CryptoRng, RngCore};
use sha2::{Digest, Sha512};

/// Random numbers from a seed that the caller has to take from a good source.
struct Seeded {
    seed: [u8; 32],
    count: u64,
}

impl RngCore for Seeded {
    fn next_u32(&mut self) -> u32 {
        rand_core::impls::next_u32_via_fill(self)
    }
    fn next_u64(&mut self) -> u64 {
        rand_core::impls::next_u64_via_fill(self)
    }
    fn fill_bytes(&mut self, out: &mut [u8]) {
        for part in out.chunks_mut(64) {
            let mut hash = Sha512::new();
            hash.update(b"ebb random 1");
            hash.update(self.seed);
            hash.update(self.count.to_le_bytes());
            self.count += 1;
            part.copy_from_slice(&hash.finalize()[..part.len()]);
        }
    }
    fn try_fill_bytes(&mut self, out: &mut [u8]) -> Result<(), rand_core::Error> {
        self.fill_bytes(out);
        Ok(())
    }
}

impl CryptoRng for Seeded {}

unsafe fn bytes<'a>(at: *const u8, length: usize) -> &'a [u8] {
    if length == 0 {
        &[]
    } else {
        slice::from_raw_parts(at, length)
    }
}

unsafe fn fixed(at: *const u8) -> [u8; 32] {
    bytes(at, 32).try_into().unwrap()
}

fn number(part: &[u8]) -> u64 {
    u64::from_le_bytes(part.try_into().unwrap())
}

/// Every opening has 40 bytes: the joules, and then the secret.
unsafe fn openings(at: *const u8, count: usize) -> Vec<Opening> {
    bytes(at, 40 * count)
        .chunks_exact(40)
        .map(|part| Opening {
            joules: number(&part[..8]),
            secret: part[8..].try_into().unwrap(),
        })
        .collect()
}

/// Every limit has 24 bytes: from, to and the joules.
unsafe fn limits(at: *const u8, count: usize) -> Vec<Limit> {
    bytes(at, 24 * count)
        .chunks_exact(24)
        .map(|part| Limit {
            from: number(&part[..8]) as usize,
            to: number(&part[8..16]) as usize,
            joules: number(&part[16..]),
        })
        .collect()
}

unsafe fn seals(at: *const u8, count: usize) -> Vec<Seal> {
    bytes(at, 32 * count)
        .chunks_exact(32)
        .map(|part| part.try_into().unwrap())
        .collect()
}

/// Memory for a caller that has none in here, such as a browser.
#[no_mangle]
pub extern "C" fn ebb_seal_buffer(length: usize) -> *mut u8 {
    Box::into_raw(vec![0u8; length].into_boxed_slice()) as *mut u8
}

/// # Safety
/// `at` has to come from `ebb_seal_buffer` with the same length.
#[no_mangle]
pub unsafe extern "C" fn ebb_seal_free(at: *mut u8, length: usize) {
    drop(Box::from_raw(core::ptr::slice_from_raw_parts_mut(
        at, length,
    )));
}

/// # Safety
/// `opening` has 40 bytes, and `out` has room for 32.
#[no_mangle]
pub unsafe extern "C" fn ebb_seal(opening: *const u8, out: *mut u8) {
    let sealed = seal(&openings(opening, 1)[0]);
    out.copy_from_nonoverlapping(sealed.as_ptr(), 32);
}

/// Returns the length of the proof. It is 0 if there is none, or if it needs more than `room`.
///
/// # Safety
/// All buffers have to be as long as their counts say, and `seed` has 32 random bytes.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn ebb_seal_prove(
    context: *const u8,
    context_length: usize,
    opened: *const u8,
    opened_count: usize,
    limit: *const u8,
    limit_count: usize,
    seed: *const u8,
    out: *mut u8,
    room: usize,
) -> usize {
    let mut random = Seeded {
        seed: fixed(seed),
        count: 0,
    };
    let proof = prove(
        bytes(context, context_length),
        &openings(opened, opened_count),
        &limits(limit, limit_count),
        &mut random,
    );
    match proof {
        Some(proof) if proof.len() <= room => {
            out.copy_from_nonoverlapping(proof.as_ptr(), proof.len());
            proof.len()
        }
        _ => 0,
    }
}

/// Returns 1 if the proof holds, and 0 if not.
///
/// # Safety
/// All buffers have to be as long as their counts say, and `seed` has 32 random bytes.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn ebb_seal_verify(
    context: *const u8,
    context_length: usize,
    seal: *const u8,
    seal_count: usize,
    limit: *const u8,
    limit_count: usize,
    proof: *const u8,
    proof_length: usize,
    seed: *const u8,
) -> i32 {
    let mut random = Seeded {
        seed: fixed(seed),
        count: 0,
    };
    i32::from(verify(
        bytes(context, context_length),
        &seals(seal, seal_count),
        &limits(limit, limit_count),
        bytes(proof, proof_length),
        &mut random,
    ))
}

/// Writes the sum of the readings and the secret that shows it, in 40 bytes.
///
/// # Safety
/// `opened` has 40 bytes for each reading, and `out` has room for 40.
#[no_mangle]
pub unsafe extern "C" fn ebb_seal_open_sum(opened: *const u8, count: usize, out: *mut u8) {
    let (joules, secret) = open_sum(&openings(opened, count));
    out.copy_from_nonoverlapping(joules.to_le_bytes().as_ptr(), 8);
    out.add(8).copy_from_nonoverlapping(secret.as_ptr(), 32);
}

/// Returns 1 if the seals add up to this sum. `sum` is what `ebb_seal_open_sum` wrote.
///
/// # Safety
/// `seal` has 32 bytes for each reading, and `sum` has 40.
#[no_mangle]
pub unsafe extern "C" fn ebb_seal_check_sum(seal: *const u8, count: usize, sum: *const u8) -> i32 {
    let sum = bytes(sum, 40);
    i32::from(check_sum(
        &seals(seal, count),
        number(&sum[..8]),
        &sum[8..].try_into().unwrap(),
    ))
}
