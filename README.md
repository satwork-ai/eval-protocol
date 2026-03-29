# The Eval Protocol

A settlement layer for verified computation over Bitcoin's Lightning Network.

## What

The Eval Protocol settles two classes of computation through a single interface:

- **Optimization:** Find inputs that improve outputs on a function. Workers search, sponsors pay for verified improvements.
- **Execution:** Compute a function correctly and prove it. Workers run inference or training, sponsors pay for verified results.

All communication travels over Sphinx onion-routed messages. All data transfer uses authenticated Lightning peer connections. All settlement uses Lightning payment channels. The protocol has exactly two dependencies: Bitcoin and Lightning.

## Documents

- [whitepaper.md](whitepaper.md) -- The Eval Protocol specification (v5)
- [sphinx-regtest-postmortem.md](sphinx-regtest-postmortem.md) -- Sphinx messaging validation results

## Prototype

The `prototype/` directory contains a working Sphinx messaging prototype that validates the protocol's communication layer over Lightning keysend:

```bash
# Start 3 LND nodes on regtest
./prototype/regtest-setup.sh

# Run the 7-message protocol lifecycle demo
python3 prototype/sphinx_demo.py

# Send messages interactively
python3 prototype/satwork_msg.py send sponsor indexer target_announce '{"target_id":"t1"}'

# Benchmark latency
python3 prototype/satwork_msg.py bench sponsor worker --count 50

# Stop
./prototype/regtest-setup.sh stop
```

Requires: bitcoind, lnd, lncli, Python 3.

## Results

7/7 protocol messages delivered across 3 LND nodes on regtest:

| Route | Mean Latency |
|-------|-------------|
| Direct (1-hop) | ~330ms |
| Routed (2-hop) | ~550ms |

All payloads under 600 bytes (41% of ~1.3KB capacity).

## Stack

```
Layer 1: Bitcoin          (consensus, finality)
Layer 2: Lightning        (payment channels, onion routing)
Layer 3: Eval Protocol    (verified computation, settlement)
```

## Contact

dev@satwork.ai
