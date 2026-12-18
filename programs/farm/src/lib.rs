#![allow(unexpected_cfgs)]
#[cfg(all(feature = "mainnet", feature = "local-fixture"))]
compile_error!("The mainnet and fixture bindings are mutually exclusive.");
#[cfg(feature = "accounts")]
mod fixture;
pub mod stream;
#[cfg(feature = "integrated")]
pub use fixture::{activate, reconcile, FARM_LEN};
#[cfg(feature = "accounts")]
pub use fixture::{checkpoint, market_delta, process};
#[cfg(all(feature = "accounts", not(feature = "integrated")))]
solana_program_entrypoint::entrypoint!(process);
#[cfg(all(target_os = "solana", not(feature = "accounts")))]
compile_error!("Select the integrated router or the isolated fixture.");
