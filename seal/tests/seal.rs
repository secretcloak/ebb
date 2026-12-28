use ebb_seal::{check_sum, open_sum, prove, seal, verify, Limit, Opening, Seal};
use rand_core::{OsRng, RngCore};

const WATTS: u64 = 536_700;

fn readings(count: usize) -> Vec<Opening> {
    (0..count)
        .map(|i| {
            let mut secret = [0; 32];
            OsRng.fill_bytes(&mut secret);
            Opening {
                joules: 10 * WATTS - 1_000 - 37 * (i as u64 % 11),
                secret,
            }
        })
        .collect()
}

/// Every five minutes in readings of ten seconds.
fn five_minutes(count: usize) -> Vec<Limit> {
    (30..=count)
        .map(|to| Limit {
            from: to - 30,
            to,
            joules: 300 * WATTS,
        })
        .collect()
}

fn sealed(openings: &[Opening]) -> Vec<Seal> {
    openings.iter().map(seal).collect()
}

#[test]
fn a_kept_limit_can_be_proved_without_the_readings() {
    let openings = readings(40);
    let limits = five_minutes(40);
    let proof = prove(b"call", &openings, &limits, &mut OsRng).unwrap();
    assert!(proof.len() < 1_100);
    assert!(verify(
        b"call",
        &sealed(&openings),
        &limits,
        &proof,
        &mut OsRng
    ));
}

#[test]
fn a_joule_too_much_leaves_no_proof() {
    let mut openings = readings(31);
    let limits = five_minutes(31);
    let used: u64 = openings[1..31].iter().map(|o| o.joules).sum();
    openings[30].joules += 300 * WATTS - used;
    assert!(prove(b"", &openings, &limits, &mut OsRng).is_some());
    openings[30].joules += 1;
    assert!(prove(b"", &openings, &limits, &mut OsRng).is_none());
}

#[test]
fn a_proof_is_worth_nothing_for_anything_else() {
    let openings = readings(33);
    let seals = sealed(&openings);
    let limits = five_minutes(33);
    let proof = prove(b"call", &openings, &limits, &mut OsRng).unwrap();
    let holds = |context: &[u8], seals: &[Seal], limits: &[Limit], proof: &[u8]| {
        verify(context, seals, limits, proof, &mut OsRng)
    };
    assert!(holds(b"call", &seals, &limits, &proof));
    assert!(!holds(b"another call", &seals, &limits, &proof));

    let mut other = limits.clone();
    other[2].joules -= 1;
    assert!(!holds(b"call", &seals, &other, &proof));
    other[2].joules += 2;
    assert!(!holds(b"call", &seals, &other, &proof));
    assert!(!holds(b"call", &seals, &limits[..3], &proof));

    let mut other = seals.clone();
    other.swap(3, 4);
    assert!(!holds(b"call", &other, &limits, &proof));
    other = seals.clone();
    other[7] = seal(&Opening {
        joules: 1,
        ..openings[7]
    });
    assert!(!holds(b"call", &other, &limits, &proof));
    other[7] = [0xff; 32];
    assert!(!holds(b"call", &other, &limits, &proof));

    for i in (0..proof.len()).step_by(29) {
        let mut other = proof.clone();
        other[i] ^= 1;
        assert!(!holds(b"call", &seals, &limits, &other));
    }
    assert!(!holds(b"call", &seals, &limits, &proof[..proof.len() - 32]));
    assert!(!holds(b"call", &seals, &limits, &[]));
}

#[test]
fn limits_that_make_no_sense_are_refused() {
    let openings = readings(5);
    for (from, to) in [(2, 2), (3, 2), (0, 6)] {
        let limits = [Limit {
            from,
            to,
            joules: u64::MAX,
        }];
        assert!(prove(b"", &openings, &limits, &mut OsRng).is_none());
        assert!(!verify(
            b"",
            &sealed(&openings),
            &limits,
            &[0; 672],
            &mut OsRng
        ));
    }
    assert!(prove(b"", &openings, &[], &mut OsRng).is_none());
}

#[test]
fn a_seal_says_nothing_about_equal_readings() {
    let mut openings = readings(2);
    openings[1].joules = openings[0].joules;
    assert_ne!(seal(&openings[0]), seal(&openings[1]));
}

#[test]
fn the_sum_can_be_shown_alone() {
    let openings = readings(20);
    let seals = sealed(&openings);
    let (joules, secret) = open_sum(&openings);
    assert_eq!(joules, openings.iter().map(|o| o.joules).sum::<u64>());
    assert!(check_sum(&seals, joules, &secret));
    assert!(!check_sum(&seals, joules - 1, &secret));
    assert!(!check_sum(&seals[1..], joules, &secret));
}
