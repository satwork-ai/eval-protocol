#!/bin/bash
# Regtest setup: bitcoind + 3 LND nodes for Sphinx messaging prototype
#
# Topology (line, not triangle -- forces multi-hop routing):
#   Sponsor -> Indexer -> Worker
#
# Usage:
#   ./tools/regtest-setup.sh          # Start everything
#   ./tools/regtest-setup.sh status   # Show node info
#   ./tools/regtest-setup.sh stop     # Stop everything
#   ./tools/regtest-setup.sh clean    # Stop and delete all data

set -e

REGTEST_DIR="$HOME/.regtest-sphinx"
BITCOIN_DIR="$REGTEST_DIR/bitcoind"
BITCOIN_RPC_PORT=18443
BITCOIN_P2P_PORT=18444

# Node configs: name, p2p_port, rpc_port, rest_port
NODES=(
    "sponsor:9750:10020:8180"
    "indexer:9751:10021:8181"
    "worker:9752:10022:8182"
)

log() { echo "[regtest] $1"; }

bitcoin_cli() {
    bitcoin-cli -regtest -datadir="$BITCOIN_DIR" -rpcport=$BITCOIN_RPC_PORT -rpcuser=regtest -rpcpassword=regtest "$@"
}

lncli_node() {
    local name=$1; shift
    local dir="$REGTEST_DIR/$name"
    local rpc_port
    for entry in "${NODES[@]}"; do
        IFS=: read -r n p2p rpc rest <<< "$entry"
        if [ "$n" = "$name" ]; then rpc_port=$rpc; break; fi
    done
    lncli --rpcserver=localhost:$rpc_port \
          --lnddir="$dir" \
          --network=regtest \
          --no-macaroons "$@"
}

write_lnd_conf() {
    local name=$1 p2p=$2 rpc=$3 rest=$4
    local dir="$REGTEST_DIR/$name"
    mkdir -p "$dir"
    cat > "$dir/lnd.conf" << EOF
[Application Options]
debuglevel=warn
listen=127.0.0.1:$p2p
rpclisten=127.0.0.1:$rpc
restlisten=127.0.0.1:$rest
no-macaroons=true
noseedbackup=true
accept-keysend=true
accept-amp=true
maxpendingchannels=10
alias=$name

[Bitcoin]
bitcoin.regtest=true
bitcoin.node=bitcoind

[Bitcoind]
bitcoind.rpchost=127.0.0.1:$BITCOIN_RPC_PORT
bitcoind.rpcuser=regtest
bitcoind.rpcpass=regtest
bitcoind.zmqpubrawblock=tcp://127.0.0.1:28330
bitcoind.zmqpubrawtx=tcp://127.0.0.1:28340
EOF
}

start_bitcoind() {
    if pgrep -f "bitcoind.*regtest" > /dev/null 2>&1; then
        log "bitcoind already running"
        return
    fi
    mkdir -p "$BITCOIN_DIR"
    cat > "$BITCOIN_DIR/bitcoin.conf" << EOF
regtest=1
server=1

[regtest]
rpcuser=regtest
rpcpassword=regtest
rpcport=$BITCOIN_RPC_PORT
port=$BITCOIN_P2P_PORT
zmqpubrawblock=tcp://127.0.0.1:28330
zmqpubrawtx=tcp://127.0.0.1:28340
fallbackfee=0.00001
txindex=1
EOF
    ulimit -n 4096 2>/dev/null || true
    bitcoind -regtest -datadir="$BITCOIN_DIR" -daemon
    log "Waiting for bitcoind..."
    for i in $(seq 1 30); do
        if bitcoin_cli getblockchaininfo > /dev/null 2>&1; then
            log "bitcoind ready"
            return
        fi
        sleep 1
    done
    log "ERROR: bitcoind failed to start"
    exit 1
}

start_lnd_nodes() {
    for entry in "${NODES[@]}"; do
        IFS=: read -r name p2p rpc rest <<< "$entry"
        local dir="$REGTEST_DIR/$name"

        if lncli_node "$name" getinfo > /dev/null 2>&1; then
            log "$name already running"
            continue
        fi

        write_lnd_conf "$name" "$p2p" "$rpc" "$rest"
        lnd --lnddir="$dir" &
        log "Starting $name (p2p=$p2p rpc=$rpc rest=$rest)..."
    done

    # Wait for all nodes (wallet auto-created via wallet-unlock-password-file)
    for entry in "${NODES[@]}"; do
        IFS=: read -r name p2p rpc rest <<< "$entry"
        for i in $(seq 1 60); do
            if lncli_node "$name" getinfo > /dev/null 2>&1; then
                log "$name ready"
                break
            fi
            sleep 1
            if [ "$i" -eq 60 ]; then
                log "ERROR: $name failed to start (check logs: $REGTEST_DIR/$name/logs/)"
                exit 1
            fi
        done
    done
}

ensure_bitcoin_wallet() {
    # Bitcoin Core 30+ doesn't auto-create a default wallet
    # Temporarily disable set -e for wallet operations
    set +e
    bitcoin_cli createwallet "regtest" > /dev/null 2>&1
    bitcoin_cli loadwallet "regtest" > /dev/null 2>&1
    set -e
    # Verify wallet is accessible
    bitcoin_cli getwalletinfo > /dev/null 2>&1 || {
        log "ERROR: Failed to create bitcoind wallet"
        exit 1
    }
    log "bitcoind wallet ready"
}

mine_blocks() {
    local count=$1
    local addr
    addr=$(bitcoin_cli getnewaddress)
    bitcoin_cli generatetoaddress "$count" "$addr" > /dev/null
    log "Mined $count blocks"
}

fund_nodes() {
    # Ensure bitcoind has a wallet for mining
    ensure_bitcoin_wallet

    # Mine initial blocks for maturity
    mine_blocks 110

    for entry in "${NODES[@]}"; do
        IFS=: read -r name p2p rpc rest <<< "$entry"

        # Check if already funded
        local balance
        balance=$(lncli_node "$name" walletbalance 2>/dev/null | python3 -c "import json,sys; print(json.load(sys.stdin).get('confirmed_balance','0'))" 2>/dev/null || echo "0")
        if [ "$balance" != "0" ]; then
            log "$name already funded ($balance sats)"
            continue
        fi

        # Get address and send coins
        local addr
        addr=$(lncli_node "$name" newaddress p2tr 2>/dev/null | python3 -c "import json,sys; print(json.load(sys.stdin)['address'])")
        bitcoin_cli sendtoaddress "$addr" 1.0 > /dev/null
        log "Funded $name at $addr"
    done

    # Mine to confirm
    mine_blocks 6
    log "Waiting for wallet sync..."
    sleep 5
}

open_channels() {
    # Line topology: sponsor -> indexer -> worker
    local pairs=("sponsor:indexer" "indexer:worker")

    for pair in "${pairs[@]}"; do
        IFS=: read -r from to <<< "$pair"

        # Get target pubkey
        local to_pubkey
        to_pubkey=$(lncli_node "$to" getinfo 2>/dev/null | python3 -c "import json,sys; print(json.load(sys.stdin)['identity_pubkey'])")

        # Get target p2p port for connecting
        local to_port
        for entry in "${NODES[@]}"; do
            IFS=: read -r n p2p rpc rest <<< "$entry"
            if [ "$n" = "$to" ]; then to_port=$p2p; break; fi
        done

        # Check if channel already exists
        local channels
        channels=$(lncli_node "$from" listchannels 2>/dev/null | python3 -c "
import json,sys
data = json.load(sys.stdin)
for c in data.get('channels', []):
    if c['remote_pubkey'] == '$to_pubkey':
        print('exists')
        break
" 2>/dev/null || echo "")
        if [ "$channels" = "exists" ]; then
            log "Channel $from -> $to already exists"
            continue
        fi

        # Connect peers
        lncli_node "$from" connect "$to_pubkey@127.0.0.1:$to_port" 2>/dev/null || true

        # Open channel (100K sats)
        lncli_node "$from" openchannel "$to_pubkey" 100000 50000 2>/dev/null
        log "Opened channel $from -> $to (100K sats)"
    done

    # Mine to confirm channels
    mine_blocks 6
    log "Channels confirmed. Waiting for gossip propagation (60s)..."
    sleep 60
    log "Gossip propagation complete"
}

show_status() {
    echo ""
    echo "=== Regtest Sphinx Network ==="
    echo ""
    for entry in "${NODES[@]}"; do
        IFS=: read -r name p2p rpc rest <<< "$entry"
        local info
        info=$(lncli_node "$name" getinfo 2>/dev/null) || { echo "$name: NOT RUNNING"; continue; }
        local pubkey=$(echo "$info" | python3 -c "import json,sys; print(json.load(sys.stdin)['identity_pubkey'])")
        local channels=$(echo "$info" | python3 -c "import json,sys; print(json.load(sys.stdin)['num_active_channels'])")
        local balance=$(lncli_node "$name" channelbalance 2>/dev/null | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('local_balance',{}).get('sat','0'))" 2>/dev/null || echo "?")
        echo "$name:"
        echo "  pubkey:   $pubkey"
        echo "  rpc:      localhost:$rpc"
        echo "  channels: $channels"
        echo "  balance:  $balance sats"
        echo ""
    done

    # Show graph
    local graph
    graph=$(lncli_node "sponsor" describegraph 2>/dev/null | python3 -c "
import json,sys
g = json.load(sys.stdin)
print(f\"Graph: {len(g.get('nodes',[]))} nodes, {len(g.get('edges',[]))} edges\")
" 2>/dev/null || echo "Graph: unknown")
    echo "$graph"
    echo ""

    # Write pubkeys to file for satwork-msg
    echo "{" > "$REGTEST_DIR/nodes.json"
    local first=true
    for entry in "${NODES[@]}"; do
        IFS=: read -r name p2p rpc rest <<< "$entry"
        local pubkey
        pubkey=$(lncli_node "$name" getinfo 2>/dev/null | python3 -c "import json,sys; print(json.load(sys.stdin)['identity_pubkey'])" 2>/dev/null || echo "unknown")
        if [ "$first" = true ]; then first=false; else echo "," >> "$REGTEST_DIR/nodes.json"; fi
        printf '  "%s": {"pubkey": "%s", "rpc": %s, "rest": %s}' "$name" "$pubkey" "$rpc" "$rest" >> "$REGTEST_DIR/nodes.json"
    done
    echo "" >> "$REGTEST_DIR/nodes.json"
    echo "}" >> "$REGTEST_DIR/nodes.json"
    log "Node info written to $REGTEST_DIR/nodes.json"
}

stop_all() {
    log "Stopping LND nodes..."
    for entry in "${NODES[@]}"; do
        IFS=: read -r name p2p rpc rest <<< "$entry"
        lncli_node "$name" stop 2>/dev/null || true
    done
    sleep 3

    log "Stopping bitcoind..."
    bitcoin_cli stop 2>/dev/null || true
    sleep 2

    # Kill any remaining
    pkill -f "lnd.*regtest-sphinx" 2>/dev/null || true
    pkill -f "bitcoind.*regtest-sphinx" 2>/dev/null || true
    log "All stopped"
}

clean_all() {
    stop_all
    log "Removing $REGTEST_DIR..."
    rm -rf "$REGTEST_DIR"
    log "Clean"
}

# Main
case "${1:-start}" in
    start)
        log "Setting up regtest Sphinx network..."
        mkdir -p "$REGTEST_DIR"
        start_bitcoind
        start_lnd_nodes
        fund_nodes
        open_channels
        show_status
        log "Ready! Use 'satwork-msg' to send messages."
        ;;
    status)
        show_status
        ;;
    stop)
        stop_all
        ;;
    clean)
        clean_all
        ;;
    *)
        echo "Usage: $0 {start|status|stop|clean}"
        exit 1
        ;;
esac
