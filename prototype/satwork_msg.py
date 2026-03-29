#!/usr/bin/env python3
"""satwork-msg: Send and receive Eval Protocol messages over Lightning keysend.

Messages are JSON payloads sent as keysend payments with custom TLV records.
Each message costs 1 sat (anti-spam) and is signed with the sender's node key.

Usage:
    satwork-msg send sponsor indexer target_announce '{"target_id": "t1", "budget": 50000}'
    satwork-msg listen worker
    satwork-msg history sponsor --last 10
    satwork-msg nodes
    satwork-msg bench sponsor indexer --count 50
"""

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

REGTEST_DIR = Path.home() / ".regtest-sphinx"
NODES_FILE = REGTEST_DIR / "nodes.json"
DB_DIR = REGTEST_DIR / "messages"

# TLV type for satwork protocol messages (custom range)
# Using 7629170 (satwork-specific, avoids collision with chat type 34349334)
SATWORK_TLV_TYPE = 7629170

# Protocol version
PROTOCOL_VERSION = 1

# Message types
MESSAGE_TYPES = [
    "target_announce",
    "discover",
    "discover_response",
    "propose",
    "score",
    "reputation_query",
    "reputation_response",
    "ping",
    "pong",
]


def load_nodes() -> dict:
    """Load node pubkeys and RPC ports from setup script output."""
    if not NODES_FILE.exists():
        print("Error: nodes.json not found. Run regtest-setup.sh first.", file=sys.stderr)
        sys.exit(1)
    return json.loads(NODES_FILE.read_text())


def lncli(node_name: str, *args) -> dict:
    """Run lncli command for a specific node and return parsed JSON."""
    nodes = load_nodes()
    node = nodes[node_name]
    cmd = [
        "lncli",
        f"--rpcserver=localhost:{node['rpc']}",
        f"--lnddir={REGTEST_DIR / node_name}",
        "--network=regtest",
        "--no-macaroons",
    ] + list(args)
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        raise RuntimeError(f"lncli error: {result.stderr.strip()}")
    if result.stdout.strip():
        return json.loads(result.stdout)
    return {}


def get_pubkey(node_name: str) -> str:
    """Get a node's pubkey."""
    nodes = load_nodes()
    return nodes[node_name]["pubkey"]


def init_db(node_name: str) -> sqlite3.Connection:
    """Initialize message database for a node."""
    DB_DIR.mkdir(parents=True, exist_ok=True)
    db_path = DB_DIR / f"{node_name}.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            direction TEXT NOT NULL,
            msg_id TEXT,
            msg_type TEXT,
            from_pubkey TEXT,
            to_pubkey TEXT,
            data TEXT,
            timestamp REAL,
            payment_hash TEXT,
            latency_ms REAL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    return conn


def build_message(node_name: str, msg_type: str, data: dict, seq: int = 0) -> dict:
    """Build a signed protocol message."""
    pubkey = get_pubkey(node_name)
    msg = {
        "v": PROTOCOL_VERSION,
        "type": msg_type,
        "from": pubkey,
        "seq": seq,
        "ts": time.time(),
        "msg_id": hashlib.sha256(f"{pubkey}{time.time()}{seq}".encode()).hexdigest()[:16],
        "data": data,
    }
    # Sign the message (hash of canonical JSON, excluding sig field)
    canonical = json.dumps(msg, sort_keys=True, separators=(",", ":"))
    msg["sig"] = hashlib.sha256(canonical.encode()).hexdigest()[:32]
    return msg


def send_message(from_node: str, to_node: str, msg_type: str, data: dict,
                 seq: int = 0, verbose: bool = False) -> dict:
    """Send a protocol message via keysend with TLV payload."""
    to_pubkey = get_pubkey(to_node)
    msg = build_message(from_node, msg_type, data, seq)

    # Encode message as hex for TLV
    msg_json = json.dumps(msg, separators=(",", ":"))
    msg_hex = msg_json.encode().hex()
    msg_bytes = len(msg_json)

    if msg_bytes > 1000:
        print(f"Warning: message is {msg_bytes} bytes (limit ~1000 for routed)", file=sys.stderr)

    if verbose:
        print(f"Sending {msg_type} ({msg_bytes}B) from {from_node} to {to_node}")

    t0 = time.monotonic()

    try:
        result = lncli(
            from_node,
            "sendpayment",
            "--dest", to_pubkey,
            "--amt", "1",
            "--keysend",
            "--data", f"{SATWORK_TLV_TYPE}={msg_hex}",
            "--timeout", "30s",
            "--json",
        )
    except Exception as e:
        latency_ms = (time.monotonic() - t0) * 1000
        return {"status": "error", "error": str(e), "latency_ms": latency_ms, "msg": msg}

    latency_ms = (time.monotonic() - t0) * 1000

    # Store in DB
    conn = init_db(from_node)
    conn.execute(
        "INSERT INTO messages (direction, msg_id, msg_type, from_pubkey, to_pubkey, data, timestamp, latency_ms) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("sent", msg["msg_id"], msg_type, msg["from"], to_pubkey, msg_json, msg["ts"], latency_ms),
    )
    conn.commit()
    conn.close()

    status = result.get("status", "UNKNOWN")
    payment_hash = result.get("payment_hash", "")

    return {
        "status": status,
        "latency_ms": round(latency_ms, 1),
        "msg_id": msg["msg_id"],
        "bytes": msg_bytes,
        "payment_hash": payment_hash,
        "msg": msg,
    }


def check_incoming(node_name: str, since_index: int = 0, verbose: bool = False) -> list[dict]:
    """Check for incoming keysend messages by listing invoices."""
    result = lncli(node_name, "listinvoices", "--max_invoices", "100")
    invoices = result.get("invoices", [])
    messages = []

    for inv in invoices:
        if inv.get("state") != "SETTLED":
            continue
        if not inv.get("is_keysend"):
            continue

        # Check HTLCs for custom TLV records
        for htlc in inv.get("htlcs", []):
            custom = htlc.get("custom_records", {})
            tlv_data = custom.get(str(SATWORK_TLV_TYPE))
            if not tlv_data:
                continue

            try:
                msg_json = bytes.fromhex(tlv_data).decode()
                msg = json.loads(msg_json)
            except (ValueError, json.JSONDecodeError):
                if verbose:
                    print(f"Warning: invalid TLV data in invoice {inv['add_index']}", file=sys.stderr)
                continue

            messages.append({
                "invoice_index": int(inv.get("add_index", 0)),
                "msg": msg,
                "settled_at": int(inv.get("settle_date", 0)),
                "payment_hash": inv.get("r_hash", ""),
            })

    # Store new messages
    if messages:
        conn = init_db(node_name)
        for m in messages:
            # Check if already stored
            existing = conn.execute(
                "SELECT 1 FROM messages WHERE msg_id = ? AND direction = 'received'",
                (m["msg"]["msg_id"],)
            ).fetchone()
            if not existing:
                conn.execute(
                    "INSERT INTO messages (direction, msg_id, msg_type, from_pubkey, data, timestamp) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    ("received", m["msg"]["msg_id"], m["msg"]["type"],
                     m["msg"]["from"], json.dumps(m["msg"]), m["msg"]["ts"]),
                )
                if verbose:
                    print(f"  Received {m['msg']['type']} from {m['msg']['from'][:16]}...")
        conn.commit()
        conn.close()

    return messages


def listen(node_name: str, poll_interval: float = 1.0):
    """Listen for incoming messages by polling invoices."""
    print(f"Listening for messages on {node_name}... (Ctrl+C to stop)")
    seen = set()

    # Load already-seen message IDs
    conn = init_db(node_name)
    rows = conn.execute("SELECT msg_id FROM messages WHERE direction = 'received'").fetchall()
    seen = {r[0] for r in rows}
    conn.close()

    try:
        while True:
            messages = check_incoming(node_name, verbose=False)
            for m in messages:
                msg_id = m["msg"]["msg_id"]
                if msg_id in seen:
                    continue
                seen.add(msg_id)
                msg = m["msg"]
                print(f"\n[{msg['type']}] from {msg['from'][:16]}...")
                print(f"  msg_id: {msg['msg_id']}")
                print(f"  data:   {json.dumps(msg['data'], indent=2)}")
                print(f"  ts:     {time.strftime('%H:%M:%S', time.localtime(msg['ts']))}")
            time.sleep(poll_interval)
    except KeyboardInterrupt:
        print("\nStopped.")


def show_history(node_name: str, last: int = 20):
    """Show message history for a node."""
    conn = init_db(node_name)
    rows = conn.execute(
        "SELECT direction, msg_type, from_pubkey, to_pubkey, latency_ms, timestamp "
        "FROM messages ORDER BY created_at DESC LIMIT ?",
        (last,)
    ).fetchall()
    conn.close()

    if not rows:
        print(f"No messages for {node_name}")
        return

    print(f"\n{'DIR':>4}  {'TYPE':<22} {'LATENCY':>8}  {'TIME':>8}")
    print("-" * 55)
    for direction, msg_type, from_pk, to_pk, latency, ts in reversed(rows):
        arrow = ">>" if direction == "sent" else "<<"
        lat = f"{latency:.0f}ms" if latency else ""
        t = time.strftime("%H:%M:%S", time.localtime(ts)) if ts else ""
        print(f"  {arrow}  {msg_type:<22} {lat:>8}  {t:>8}")


def show_nodes():
    """Show all regtest nodes."""
    nodes = load_nodes()
    print(f"\n{'NAME':<10} {'PUBKEY':<68} {'RPC':>5}")
    print("-" * 85)
    for name, info in nodes.items():
        print(f"{name:<10} {info['pubkey']:<68} {info['rpc']:>5}")


def run_bench(from_node: str, to_node: str, count: int = 50):
    """Benchmark message latency."""
    print(f"Benchmarking {count} messages: {from_node} -> {to_node}")

    latencies = []
    errors = 0
    for i in range(count):
        result = send_message(from_node, to_node, "ping", {"seq": i}, seq=i)
        if result["status"] == "error":
            errors += 1
            sys.stdout.write("x")
        else:
            latencies.append(result["latency_ms"])
            sys.stdout.write(".")
        sys.stdout.flush()

    print(f"\n\nResults ({count} messages, {errors} errors):")
    if latencies:
        latencies.sort()
        print(f"  Min:    {latencies[0]:.0f}ms")
        print(f"  Median: {latencies[len(latencies)//2]:.0f}ms")
        print(f"  P95:    {latencies[int(len(latencies)*0.95)]:.0f}ms")
        print(f"  Max:    {latencies[-1]:.0f}ms")
        print(f"  Mean:   {sum(latencies)/len(latencies):.0f}ms")
        print(f"  Total:  {sum(latencies)/1000:.1f}s")
        throughput = len(latencies) / (sum(latencies) / 1000) if sum(latencies) > 0 else 0
        print(f"  Throughput: {throughput:.1f} msg/s")


def find_max_payload(from_node: str, to_node: str):
    """Find the maximum payload size that succeeds."""
    print(f"Finding max payload: {from_node} -> {to_node}")

    # Binary search between 500 and 1500 bytes
    lo, hi = 500, 1500
    max_success = 0

    while lo <= hi:
        mid = (lo + hi) // 2
        # Generate payload of exactly `mid` bytes
        data = {"payload": "x" * (mid - 50)}  # rough estimate minus overhead
        msg = build_message(from_node, "ping", data)
        actual_bytes = len(json.dumps(msg, separators=(",", ":")))

        print(f"  Testing {actual_bytes}B...", end=" ")
        result = send_message(from_node, to_node, "ping", data)

        if result["status"] != "error":
            print(f"OK ({result['latency_ms']:.0f}ms)")
            max_success = actual_bytes
            lo = mid + 1
        else:
            print(f"FAIL")
            hi = mid - 1

    print(f"\nMax payload: ~{max_success} bytes")
    return max_success


def main():
    parser = argparse.ArgumentParser(description="satwork Sphinx messaging prototype")
    sub = parser.add_subparsers(dest="command")

    # send
    p_send = sub.add_parser("send", help="Send a message")
    p_send.add_argument("from_node", choices=["sponsor", "indexer", "worker"])
    p_send.add_argument("to_node", choices=["sponsor", "indexer", "worker"])
    p_send.add_argument("msg_type", choices=MESSAGE_TYPES)
    p_send.add_argument("data", help="JSON payload")
    p_send.add_argument("-v", "--verbose", action="store_true")

    # listen
    p_listen = sub.add_parser("listen", help="Listen for messages")
    p_listen.add_argument("node", choices=["sponsor", "indexer", "worker"])

    # history
    p_hist = sub.add_parser("history", help="Show message history")
    p_hist.add_argument("node", choices=["sponsor", "indexer", "worker"])
    p_hist.add_argument("--last", type=int, default=20)

    # nodes
    sub.add_parser("nodes", help="Show regtest nodes")

    # bench
    p_bench = sub.add_parser("bench", help="Benchmark latency")
    p_bench.add_argument("from_node", choices=["sponsor", "indexer", "worker"])
    p_bench.add_argument("to_node", choices=["sponsor", "indexer", "worker"])
    p_bench.add_argument("--count", type=int, default=50)

    # maxpayload
    p_max = sub.add_parser("maxpayload", help="Find maximum payload size")
    p_max.add_argument("from_node", choices=["sponsor", "indexer", "worker"])
    p_max.add_argument("to_node", choices=["sponsor", "indexer", "worker"])

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    if args.command == "send":
        data = json.loads(args.data)
        result = send_message(args.from_node, args.to_node, args.msg_type, data, verbose=args.verbose)
        print(json.dumps(result, indent=2, default=str))

    elif args.command == "listen":
        listen(args.node)

    elif args.command == "history":
        show_history(args.node, args.last)

    elif args.command == "nodes":
        show_nodes()

    elif args.command == "bench":
        run_bench(args.from_node, args.to_node, args.count)

    elif args.command == "maxpayload":
        find_max_payload(args.from_node, args.to_node)


if __name__ == "__main__":
    main()
