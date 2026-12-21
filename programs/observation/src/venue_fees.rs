//! DAMM v2 V1 PoolFeesStruct, including the eight-byte Anchor tag.
//! The pool owner, mint pair, version, status and full range are checked by
//! the caller. The router and observer compile this same decoder.
pub const SCALE: u64 = 1_000_000_000;
const MAX_V1: u64 = SCALE / 100 * 99;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Fees {
    pub numerator: u64,
    pub only_b: bool,
}

fn field<const N: usize>(d: &[u8], at: usize) -> Option<[u8; N]> {
    d.get(at..at + N)?.try_into().ok()
}

/// Lean's fixed and linear schedules share DAMM's aligned time scheduler.
/// The volatility reference can decay before the trade. The accumulator
/// used to charge this trade changes only *after* a swap.
#[inline(never)]
pub fn current(d: &[u8], now: u64) -> Option<Fees> {
    if d.len() != 1112
        || d[16..22] != [0; 6]
        || d[40..48] != [0; 8]
        || d[54..56] != [0; 2]
        || d[484] > 1
        || d[486] != 1
    {
        return None;
    }
    let read = |at| Some(u64::from_le_bytes(field(d, at)?));
    let elapsed = now.checked_sub(read(472)?)?;
    let cliff = read(8)?;
    let periods = u64::from(u16::from_le_bytes(field(d, 22)?));
    let frequency = read(24)?;
    let reduction = read(32)?;
    // The bounds below are Lean's accepted DAMM terms, independent of the
    // chosen sale. This also excludes unsupported scheduler layouts.
    let steps = match (periods, frequency, reduction) {
        (0, 0, 0) => 0,
        (0, _, _) | (_, 0, _) | (_, _, 0) => return None,
        _ => (elapsed / frequency).min(periods),
    };
    let last = cliff.checked_sub(reduction.checked_mul(periods)?)?;
    if cliff > SCALE / 2
        || periods.checked_mul(frequency)? > 86_400
        || !(SCALE / 10_000..=SCALE / 10).contains(&last)
    {
        return None;
    }
    let base = cliff - steps * reduction;
    let variable = match d[56] {
        0 if d[57..152] == [0; 95] => 0,
        1 => {
            let max = u32::from_le_bytes(field(d, 64)?);
            let control = u32::from_le_bytes(field(d, 68)?);
            let step = u16::from_le_bytes(field(d, 72)?);
            let vol = u128::from_le_bytes(field(d, 120)?);
            let small = |at| Some(u16::from_le_bytes(field(d, at)?));
            if d[57..64] != [0; 7]
                || step != 1
                || max > 0xffffff
                || control > 0xffffff
                || small(74)? >= small(76)?
                || small(78)? >= 10_000
                || read(80)? > now
                || u128::from_le_bytes(field(d, 88)?) != (1u128 << 64) / 10_000
                || vol > u128::from(max)
                || u128::from_le_bytes(field(d, 136)?) > u128::from(max)
            {
                return None;
            }
            let v = vol * u128::from(step);
            let fee = (v * v)
                .checked_mul(u128::from(control))?
                .div_ceil(100_000_000_000);
            u64::try_from(fee).ok()?
        }
        _ => return None,
    };
    Some(Fees {
        numerator: base.checked_add(variable)?.min(MAX_V1),
        only_b: d[484] == 1,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn live_schedule_is_measured_from_activation_and_adds_volatility() {
        let mut pool = [0u8; 1112];
        pool[486] = 1;
        pool[484] = 1;
        pool[472..480].copy_from_slice(&1000u64.to_le_bytes());
        pool[8..16].copy_from_slice(&500_000_000u64.to_le_bytes());
        pool[22..24].copy_from_slice(&8u16.to_le_bytes());
        pool[24..32].copy_from_slice(&60u64.to_le_bytes());
        pool[32..40].copy_from_slice(&60_000_000u64.to_le_bytes());
        assert_eq!(current(&pool, 999), None);
        for (time, fee) in [
            (1000, 500_000_000),
            (1059, 500_000_000),
            (1060, 440_000_000),
            (1479, 80_000_000),
            (1480, 20_000_000),
            (9999, 20_000_000),
        ] {
            assert_eq!(
                current(&pool, time),
                Some(Fees {
                    numerator: fee,
                    only_b: true
                })
            );
        }
        pool[56] = 1;
        pool[64..68].copy_from_slice(&14_460_000u32.to_le_bytes());
        pool[68..72].copy_from_slice(&1913u32.to_le_bytes());
        pool[72..74].copy_from_slice(&1u16.to_le_bytes());
        pool[74..76].copy_from_slice(&10u16.to_le_bytes());
        pool[76..78].copy_from_slice(&120u16.to_le_bytes());
        pool[78..80].copy_from_slice(&5000u16.to_le_bytes());
        pool[88..104].copy_from_slice(&((1u128 << 64) / 10_000).to_le_bytes());
        pool[120..136].copy_from_slice(&14_460_000u128.to_le_bytes());
        assert_eq!(current(&pool, 1480).unwrap().numerator, 23_999_923);
        assert_eq!(current(&pool, 1010).unwrap().numerator, 503_999_923);
        pool[16] = 1;
        assert_eq!(current(&pool, 1480), None);
        pool[16] = 0;
        pool[484] = 2;
        assert_eq!(current(&pool, 1480), None);
        assert_eq!(current(&pool[..500], 1480), None);
    }
}
