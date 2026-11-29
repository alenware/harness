# Phase 0 dispute compute probe

From `poc/dev3pack/program/` with Agave 3.1.10 and SBF platform-tools v1.52:

```bash
cargo build-sbf --manifest-path crates/dispute_compute_probe/Cargo.toml --tools-version v1.52 --sbf-out-dir target/deploy -- --locked
cargo test --locked -p dispute_compute_probe --features measurement --test dispute_compute -- --nocapture
```
