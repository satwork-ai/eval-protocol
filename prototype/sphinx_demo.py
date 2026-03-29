#!/usr/bin/env python3
"""Sphinx messaging demo: 7-message Eval Protocol lifecycle over Lightning.

Runs the full protocol flow across 3 regtest nodes:
  1. Sponsor announces target to Indexer
  2. Worker queries Indexer for targets
  3. Indexer responds to Worker with target list
  4. Worker submits proposal to Sponsor (routed through Indexer)
  5. Sponsor returns score to Worker (routed through Indexer)
  6. Worker queries Indexer for reputation
  7. Indexer responds with reputation data

Usage:
    python3 tools/sphinx_demo.py
    python3 tools/sphinx_demo.py --verbose
"""

import json
import sys
import time

from satwork_msg import send_message, check_incoming, load_nodes, MESSAGE_TYPES

DIVIDER = "-" * 60


def step(n: int, description: str):
    """Print a step header."""
    print(f"\n{'=' * 60}")
    print(f"  Step {n}: {description}")
    print(f"{'=' * 60}")


def demo(verbose: bool = False):
    # Verify nodes are running
    try:
        nodes = load_nodes()
    except SystemExit:
        print("Error: regtest network not running. Run tools/regtest-setup.sh first.")
        sys.exit(1)

    print("\nEval Protocol Lifecycle Demo")
    print("Three nodes: Sponsor, Indexer, Worker")
    print(f"Topology: Sponsor -> Indexer -> Worker (line)")
    print(DIVIDER)

    results = []
    t_start = time.monotonic()

    # Step 1: Sponsor announces target to Indexer (direct channel)
    step(1, "Sponsor -> Indexer: target_announce")
    r = send_message("sponsor", "indexer", "target_announce", {
        "target_id": "hyperparams-01",
        "budget_sats": 50000,
        "direction": "minimize",
        "params": [
            {"name": "lr", "type": "float", "min": 0.0001, "max": 0.1},
            {"name": "batch_size", "type": "int", "min": 8, "max": 256},
            {"name": "dropout", "type": "float", "min": 0.0, "max": 0.5},
        ],
        "baseline_score": 2.34,
        "r_base": 100,
        "M": 0.5,
        "K": 144,
    }, verbose=verbose)
    print(f"  Status: {r['status']}")
    print(f"  Latency: {r['latency_ms']:.0f}ms")
    print(f"  Payload: {r['bytes']}B")
    results.append(("target_announce", "sponsor->indexer", r))

    # Step 2: Worker queries Indexer for targets (direct channel)
    step(2, "Worker -> Indexer: discover")
    r = send_message("worker", "indexer", "discover", {
        "domain": "ml",
        "capability": ["float", "int"],
        "min_budget": 10000,
    }, seq=1, verbose=verbose)
    print(f"  Status: {r['status']}")
    print(f"  Latency: {r['latency_ms']:.0f}ms")
    print(f"  Payload: {r['bytes']}B")
    results.append(("discover", "worker->indexer", r))

    # Step 3: Indexer responds to Worker with target list (direct channel)
    step(3, "Indexer -> Worker: discover_response")
    r = send_message("indexer", "worker", "discover_response", {
        "request_id": results[-1][2]["msg"]["msg_id"],
        "targets": [
            {
                "target_id": "hyperparams-01",
                "sponsor": nodes["sponsor"]["pubkey"][:16] + "...",
                "budget_remaining": 50000,
                "baseline_score": 2.34,
                "direction": "minimize",
                "freshness": 0.95,
                "params": ["lr", "batch_size", "dropout"],
            },
        ],
        "kg_priors": [
            {"from_target": "hyperparams-00", "suggested_lr": 0.003, "confidence": 0.7},
        ],
    }, seq=2, verbose=verbose)
    print(f"  Status: {r['status']}")
    print(f"  Latency: {r['latency_ms']:.0f}ms")
    print(f"  Payload: {r['bytes']}B  (largest message type)")
    results.append(("discover_response", "indexer->worker", r))

    # Step 4: Worker submits proposal to Sponsor (ROUTED through Indexer)
    step(4, "Worker -> Sponsor: propose (routed via Indexer)")
    r = send_message("worker", "sponsor", "propose", {
        "target_id": "hyperparams-01",
        "params": {"lr": 0.003, "batch_size": 64, "dropout": 0.15},
        "claimed_score": 2.18,
    }, seq=3, verbose=verbose)
    print(f"  Status: {r['status']}")
    print(f"  Latency: {r['latency_ms']:.0f}ms  (routed through indexer)")
    if r.get("bytes"):
        print(f"  Payload: {r['bytes']}B")
    if r["status"] == "error":
        print(f"  Error: {r.get('error', 'unknown')}")
    results.append(("propose", "worker->sponsor (routed)", r))

    # Step 5: Sponsor returns score to Worker (ROUTED through Indexer)
    step(5, "Sponsor -> Worker: score (routed via Indexer)")
    r = send_message("sponsor", "worker", "score", {
        "target_id": "hyperparams-01",
        "proposal_id": results[-1][2].get("msg", {}).get("msg_id", "unknown"),
        "score": 2.18,
        "improved": True,
        "delta": 0.16,
        "reward_sats": 150,
    }, seq=4, verbose=verbose)
    print(f"  Status: {r['status']}")
    print(f"  Latency: {r['latency_ms']:.0f}ms  (routed through indexer)")
    if r.get("bytes"):
        print(f"  Payload: {r['bytes']}B")
    if r["status"] == "error":
        print(f"  Error: {r.get('error', 'unknown')}")
    results.append(("score", "sponsor->worker (routed)", r))

    # Step 6: Worker queries Indexer for reputation (direct channel)
    step(6, "Worker -> Indexer: reputation_query")
    r = send_message("worker", "indexer", "reputation_query", {
        "pubkey": nodes["sponsor"]["pubkey"],
        "context": "hyperparams-01",
    }, seq=5, verbose=verbose)
    print(f"  Status: {r['status']}")
    print(f"  Latency: {r['latency_ms']:.0f}ms")
    print(f"  Payload: {r['bytes']}B")
    results.append(("reputation_query", "worker->indexer", r))

    # Step 7: Indexer responds with reputation data (direct channel)
    step(7, "Indexer -> Worker: reputation_response")
    r = send_message("indexer", "worker", "reputation_response", {
        "request_id": results[-1][2]["msg"]["msg_id"],
        "pubkey": nodes["sponsor"]["pubkey"][:16] + "...",
        "improvements": 47,
        "avg_delta": 0.08,
        "channel_capacity_sats": 500000,
        "channel_age_blocks": 14400,
        "targets_sponsored": 3,
        "reliability": 0.98,
    }, seq=6, verbose=verbose)
    print(f"  Status: {r['status']}")
    print(f"  Latency: {r['latency_ms']:.0f}ms")
    print(f"  Payload: {r['bytes']}B")
    results.append(("reputation_response", "indexer->worker", r))

    # Summary
    t_total = (time.monotonic() - t_start) * 1000

    print(f"\n{'=' * 60}")
    print(f"  RESULTS")
    print(f"{'=' * 60}")
    print()

    successes = sum(1 for _, _, r in results if r["status"] != "error")
    errors = len(results) - successes
    latencies = [r["latency_ms"] for _, _, r in results if r["status"] != "error"]
    direct = [r["latency_ms"] for name, route, r in results
              if r["status"] != "error" and "routed" not in route]
    routed = [r["latency_ms"] for name, route, r in results
              if r["status"] != "error" and "routed" in route]
    bytes_total = sum(r.get("bytes", 0) for _, _, r in results if r["status"] != "error")

    print(f"  Messages:  {successes}/{len(results)} delivered ({errors} errors)")
    print(f"  Total:     {t_total:.0f}ms end-to-end")
    print()

    if latencies:
        print(f"  All messages:")
        print(f"    Mean:    {sum(latencies)/len(latencies):.0f}ms")
        print(f"    Min:     {min(latencies):.0f}ms")
        print(f"    Max:     {max(latencies):.0f}ms")
    if direct:
        print(f"  Direct (1-hop):")
        print(f"    Mean:    {sum(direct)/len(direct):.0f}ms")
    if routed:
        print(f"  Routed (2-hop via Indexer):")
        print(f"    Mean:    {sum(routed)/len(routed):.0f}ms")
    print(f"  Total bytes: {bytes_total}B across {successes} messages")
    print()

    print(f"  {'TYPE':<22} {'ROUTE':<28} {'MS':>6} {'BYTES':>5}")
    print(f"  {'-'*65}")
    for name, route, r in results:
        status = "OK" if r["status"] != "error" else "FAIL"
        lat = f"{r['latency_ms']:.0f}" if r["status"] != "error" else "---"
        b = f"{r.get('bytes', '?')}" if r["status"] != "error" else "---"
        print(f"  {name:<22} {route:<28} {lat:>6} {b:>5}")

    # Verify messages received
    print(f"\n  Verifying receipt...")
    time.sleep(2)  # Allow settlement propagation

    for node in ["indexer", "worker", "sponsor"]:
        msgs = check_incoming(node, verbose=False)
        received = [m for m in msgs if m["msg"].get("type") in MESSAGE_TYPES]
        print(f"    {node}: {len(received)} messages received")

    print()
    if errors == 0:
        print("  The Eval Protocol speaks Lightning.")
    else:
        print(f"  {errors} messages failed. Check node status and channel liquidity.")


if __name__ == "__main__":
    verbose = "--verbose" in sys.argv or "-v" in sys.argv
    demo(verbose=verbose)
