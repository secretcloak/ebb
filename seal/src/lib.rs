//! Meter readings that nobody can read, and proofs about them.
//!
//! A meter can sign a *seal* instead of a reading. The seal fixes the reading, but does not show
//! it (a Pedersen commitment on the Ristretto group). Only the site gets the *opening*, the secret
//! number that the meter put into it.
//!
//! Seals can be added up: the sum of the seals is a seal of the sum. So the site can prove that
//! the energy of any five minutes is below a limit. It shows that what is left up to the limit is
//! a number between 0 and 2^64, and nothing else about it (one Bulletproof for all of them). With
//! more energy than the limit that number would be negative, and there is no proof.

use bulletproofs::{BulletproofGens, PedersenGens, RangeProof};
use curve25519_dalek::ristretto::{CompressedRistretto, RistrettoPoint};
use curve25519_dalek::scalar::Scalar;
use curve25519_dalek::traits::Identity;
use merlin::Transcript;
use sha2::Sha512;

mod interface;

/// One reading as the site knows it.
#[derive(Clone, Copy)]
pub struct Opening {
    pub joules: u64,
    pub secret: [u8; 32],
}

/// The readings from `from` up to, but not including, `to` hold at most this much energy.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limit {
    pub from: usize,
    pub to: usize,
    pub joules: u64,
}

pub type Seal = [u8; 32];

const BITS: usize = 64;

/// More limits than this would make a proof slow to check.
pub const MOST_LIMITS: usize = 4096;

fn scalar(secret: &[u8; 32]) -> Scalar {
    Scalar::hash_from_bytes::<Sha512>(secret)
}

pub fn seal(opening: &Opening) -> Seal {
    PedersenGens::default()
        .commit(Scalar::from(opening.joules), scalar(&opening.secret))
        .compress()
        .to_bytes()
}

fn fits(limits: &[Limit], readings: usize) -> bool {
    !limits.is_empty()
        && limits.len() <= MOST_LIMITS
        && limits.iter().all(|l| l.from < l.to && l.to <= readings)
}

/// The proof is about these seals and limits, and only counts together with `context`.
fn transcript(context: &[u8], seals: &[Seal], limits: &[Limit]) -> Transcript {
    let mut transcript = Transcript::new(b"ebb sealed readings 1");
    transcript.append_message(b"context", context);
    transcript.append_u64(b"seals", seals.len() as u64);
    for seal in seals {
        transcript.append_message(b"seal", seal);
    }
    transcript.append_u64(b"limits", limits.len() as u64);
    for limit in limits {
        transcript.append_u64(b"from", limit.from as u64);
        transcript.append_u64(b"to", limit.to as u64);
        transcript.append_u64(b"joules", limit.joules);
    }
    transcript
}

/// Returns nothing if one of the limits was not kept. There is no proof then.
pub fn prove<R: rand_core::RngCore + rand_core::CryptoRng>(
    context: &[u8],
    openings: &[Opening],
    limits: &[Limit],
    random: &mut R,
) -> Option<Vec<u8>> {
    if !fits(limits, openings.len()) {
        return None;
    }
    let secrets: Vec<Scalar> = openings.iter().map(|o| scalar(&o.secret)).collect();
    let mut left = Vec::new();
    let mut blindings = Vec::new();
    for limit in limits {
        let used = openings[limit.from..limit.to]
            .iter()
            .try_fold(0u64, |sum, o| sum.checked_add(o.joules))?;
        left.push(limit.joules.checked_sub(used)?);
        blindings.push(-secrets[limit.from..limit.to].iter().sum::<Scalar>());
    }
    // The method needs a power of two, so the last one is proved several times.
    let count = limits.len().next_power_of_two();
    left.resize(count, *left.last()?);
    blindings.resize(count, *blindings.last()?);
    let seals: Vec<Seal> = openings.iter().map(seal).collect();
    let (proof, _) = RangeProof::prove_multiple_with_rng(
        &BulletproofGens::new(BITS, count),
        &PedersenGens::default(),
        &mut transcript(context, &seals, limits),
        &left,
        &blindings,
        BITS,
        random,
    )
    .ok()?;
    Some(proof.to_bytes())
}

pub fn verify<R: rand_core::RngCore + rand_core::CryptoRng>(
    context: &[u8],
    seals: &[Seal],
    limits: &[Limit],
    proof: &[u8],
    random: &mut R,
) -> bool {
    if !fits(limits, seals.len()) {
        return false;
    }
    let Ok(proof) = RangeProof::from_bytes(proof) else {
        return false;
    };
    // The sum of the first readings, for every number of them.
    let mut sums = vec![RistrettoPoint::identity()];
    for seal in seals {
        let Some(point) = CompressedRistretto(*seal).decompress() else {
            return false;
        };
        sums.push(sums[sums.len() - 1] + point);
    }
    let pedersen = PedersenGens::default();
    let mut left: Vec<CompressedRistretto> = limits
        .iter()
        .map(|l| {
            let limit = pedersen.commit(Scalar::from(l.joules), Scalar::ZERO);
            (limit - (sums[l.to] - sums[l.from])).compress()
        })
        .collect();
    let count = limits.len().next_power_of_two();
    left.resize(count, left[left.len() - 1]);
    proof
        .verify_multiple_with_rng(
            &BulletproofGens::new(BITS, count),
            &pedersen,
            &mut transcript(context, seals, limits),
            &left,
            BITS,
            random,
        )
        .is_ok()
}

/// The secret number that shows the sum of some readings, and nothing about the single ones.
pub fn open_sum(openings: &[Opening]) -> (u64, [u8; 32]) {
    let joules = openings.iter().map(|o| o.joules).sum();
    let secret: Scalar = openings.iter().map(|o| scalar(&o.secret)).sum();
    (joules, secret.to_bytes())
}

pub fn check_sum(seals: &[Seal], joules: u64, secret: &[u8; 32]) -> bool {
    let Some(secret) = Option::<Scalar>::from(Scalar::from_canonical_bytes(*secret)) else {
        return false;
    };
    let mut sum = RistrettoPoint::identity();
    for seal in seals {
        let Some(point) = CompressedRistretto(*seal).decompress() else {
            return false;
        };
        sum += point;
    }
    PedersenGens::default().commit(Scalar::from(joules), secret) == sum
}
