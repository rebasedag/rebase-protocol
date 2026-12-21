//! Permissionless observations of a single compile-time market.
#![allow(unexpected_cfgs)]
#[cfg(all(feature = "mainnet", feature = "local-fixture"))]
compile_error!("The mainnet and fixture bindings are mutually exclusive.");
#[cfg(all(
    target_os = "solana",
    not(any(feature = "local-fixture", feature = "mainnet"))
))]
compile_error!("Missing reviewed mainnet bindings. No production entrypoint.");
#[cfg(any(feature = "local-fixture", feature = "mainnet"))]
mod instruction;
#[cfg(any(feature = "local-fixture", feature = "mainnet"))]
use instruction::process;
#[cfg(any(feature = "local-fixture", feature = "mainnet"))]
solana_program_entrypoint::entrypoint!(process);
#[cfg(any(test, any(feature = "local-fixture", feature = "mainnet")))]
mod filter;
#[cfg(test)]
#[cfg_attr(feature = "damm-v2", path = "damm_tests.rs")]
mod tests;
#[cfg(all(
    feature = "damm-v2",
    any(test, feature = "local-fixture", feature = "mainnet")
))]
mod venue_fees;
