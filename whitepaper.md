# The Eval Protocol: Verified Computation over Lightning

**Abstract.** We propose a protocol for settling verified computation over the Bitcoin Lightning Network. The protocol supports two classes of computation: optimization (find inputs that improve outputs on a function) and execution (compute a function correctly and prove it). Sponsors define functions and fund bounties. Workers perform computation and earn rewards. Verification is dual-track: zero-knowledge proofs for public functions, multi-validator consensus for private functions. Point time-locked contracts (PTLCs) settle payment atomically -- the cryptographic proof and the payment authorization are the same object. All communication travels over Sphinx onion-routed messages. All data transfer uses authenticated Lightning peer connections. All settlement uses Lightning payment channels. The protocol has exactly two dependencies: Bitcoin and Lightning. Bitcoin proof-of-work is an instance of the same incentive loop where the objective function is SHA-256. The Eval Protocol generalizes this loop to any deterministic function, creating a permissionless network for verified computation that requires no trusted coordinator, no external messaging layer, and no additional consensus mechanism.

## 1. Introduction

Bitcoin demonstrated that economic incentives can coordinate massive computation without central authority. Miners search for inputs (nonces) that produce desirable outputs (hashes below a difficulty threshold) on a known function (SHA-256), verified by re-execution, and settled with payment (block rewards). The computation secures the network but is otherwise discarded.

Bitcoin's proof-of-work is an instance of a general incentive loop: search for inputs that improve outputs on a function, verify correctness, settle with payment. Bitcoin fixes all four components. Generalizing each yields a protocol for useful verified computation:

- **Any deterministic function** replaces SHA-256
- **Any improvement criterion** replaces the difficulty threshold
- **Lightning micropayments** replace block rewards
- **Zero-knowledge proofs** replace re-execution for verification
- **Sphinx onion routing** replaces gossip for communication

The result is a network where sponsors post objective functions with budgets, workers search for improving inputs, proofs verify correctness, and payments settle atomically. The network produces useful outputs -- optimized parameters, discovered configurations, solved problems -- rather than discarded hashes.

The protocol is a Layer 3 on Bitcoin:

```
Layer 1: Bitcoin          (consensus, finality)
Layer 2: Lightning        (payment channels, onion routing)
Layer 3: Eval Protocol    (verified computation, settlement)
```

Lightning provides both the payment layer (PTLCs) and the communication layer (Sphinx). The Eval Protocol adds computation verification -- something neither Bitcoin nor Lightning provides alone.

## 2. Definitions

A **target** T = (f, d, b, s) consists of:
- f: a deterministic evaluation function mapping inputs to scores
- d: a direction (maximize or minimize)
- b: a budget in satoshis
- s: the current best score (baseline)

A **proposal** is a candidate input x to function f.

An **improvement** occurs when f(x) is strictly better than s in direction d.

A **node** is a Lightning Network node identified by its public key. Every protocol participant is a node.

## 3. Network Participants

The protocol defines four participant roles. A single node may fill multiple roles simultaneously. All participants are Lightning Network nodes identified by public keys. Lightning itself is the substrate -- it provides the communication layer (Sphinx onion routing), the data transfer layer (BOLT 8 peer connections), and the settlement layer (PTLCs). It is not a participant role.

### 3.1 Sponsor

A sponsor publishes targets and funds their budgets. The sponsor compiles an evaluation function f into a deterministic representation R(f) -- either an executable (for trusted evaluation), a zero-knowledge circuit (for trustless evaluation), or a private function run on the sponsor's own machine (for federated evaluation). The sponsor locks budget b in Lightning payment channels.

**Interactions:** Announces targets to indexers. Receives proposals from workers. Returns scores to workers. Settles payments via PTLCs.

### 3.2 Worker

A worker searches for inputs that improve target scores and earns rewards for verified improvements. Workers may specialize by domain, function type, or search strategy. A worker that earns sats can spend them posting its own targets, creating a recursive optimization loop.

**Interactions:** Queries indexers for targets. Submits proposals to sponsors or evaluators. Claims payment via PTLCs upon proof verification.

### 3.3 Evaluator

An evaluator executes the function f on proposed inputs and produces proofs of correct evaluation. The evaluator may be:
- The sponsor (federated evaluation of private functions)
- Any third party (public functions, evaluation as a service)
- The worker itself (local evaluation with ZK proof generation)
- A ZK circuit (trustless, no human evaluator needed)

**Interactions:** Receives proposals. Executes evaluation. Returns scores and proofs.

### 3.4 Indexer

An indexer aggregates target announcements, maintains a knowledge graph of prior solutions, tracks reputation, and serves discovery queries. Indexers are protocol participants, not external infrastructure. Each indexer holds a partial, overlapping view of the network's knowledge -- a shard of the global knowledge graph.

No single indexer holds the complete graph. The global state is the union of all indexers' knowledge, but it exists only as a concept. Two indexers can hold different entries and both be correct. There is no consistency requirement and no double-spend problem for knowledge.

Indexers discover each other and advertise their presence through Lightning's gossip protocol (BOLT 7). An indexer sets a custom feature bit in its `node_announcement`. Workers scan the gossip graph for nodes advertising this bit and query them directly.

**Interactions:** Receives target announcements from sponsors. Serves discovery queries from workers. Exchanges knowledge graph fragments with other indexers. Charges query fees via keysend micropayments. Optionally acts as a mailbox for offline nodes.

### 3.5 The Lightning Substrate

All participants are Lightning Network nodes. Lightning provides three primitives that the protocol uses:

1. **Sphinx onion messages** -- Private, authenticated, anonymous messaging between nodes. Used for signaling: target announcements, proposals, scores, reputation queries. Messages are onion-routed through intermediate nodes that cannot read the content or identify the sender/receiver.

2. **BOLT 8 peer connections** -- Direct, authenticated TCP connections between Lightning nodes. Used for bulk data transfer: evaluation functions, datasets, ZK proofs. Negotiated via Sphinx, ephemeral, disconnected after transfer.

3. **PTLCs (Point Time-Locked Contracts)** -- Conditional payments where the payment is released upon presentation of a valid adaptor signature. Used for settlement: the ZK proof of correct evaluation produces the scalar that unlocks the payment.

PTLCs require Taproot-enabled Lightning channels with adaptor signature support. Until PTLCs are broadly deployed, the protocol operates over HTLCs with hash-based contingent payments, sacrificing the elegant proof-payment binding for a functional equivalent with weaker privacy properties.

## 4. Communication

### 4.1 Sphinx Signaling

All protocol control messages travel as Sphinx onion-routed messages between node pubkeys. A sending node constructs a layered encryption packet that intermediate routing nodes peel one layer at a time, learning only the next hop. The sender and receiver are hidden from all intermediaries.

Protocol messages include:
- Target announcements (sponsor to indexer)
- Discovery queries and responses (worker to indexer)
- Proposal submissions (worker to sponsor/evaluator)
- Score responses (evaluator to worker)
- Reputation queries (any node to any node)
- Knowledge graph queries (any node to indexer)

Messages are sent as keysend payments with custom TLV (Type-Length-Value) records. Each message carries a 1-satoshi micropayment, providing natural anti-spam: sending messages costs money. At scale, this creates a micropayment flow from information consumers to information producers throughout the network.

### 4.2 Bulk Data via BOLT 8

Sphinx packets carry approximately 1,300 bytes of payload -- sufficient for parameter sets, scores, and small proofs, but insufficient for evaluation functions, datasets, or large ZK proofs. Large payloads are referenced by content hash in Sphinx messages and transferred over direct BOLT 8 peer connections.

The flow:
1. Sender includes content hash in Sphinx message
2. Receiver requests the data via Sphinx reply
3. Nodes negotiate a direct BOLT 8 connection (Lightning's authenticated wire protocol)
4. Bulk data transfers over custom Lightning wire messages
5. Receiver verifies content hash, disconnects

No HTTP. No external storage. No additional dependencies. BOLT 8 connections are authenticated by Lightning node keys and encrypted by the same transport security used for payment channel messages.

### 4.3 Offline Nodes and Mailboxes

Sphinx messages are ephemeral -- if the destination node is offline, the message is dropped. For participants that cannot maintain constant uptime, indexers serve as mailboxes. A sponsor or worker sets a blinded reply path through an always-online indexer. The indexer holds encrypted messages until the node reconnects and retrieves them.

Mailbox service is a revenue stream for indexers, paid via keysend micropayments per message held and delivered.

### 4.4 Service Discovery

Indexers advertise their presence through Lightning's existing gossip protocol (BOLT 7). Each indexer sets a custom feature bit in its `node_announcement` message, which propagates to all nodes in the network through standard Lightning gossip. A new participant scans the gossip graph for nodes advertising the Eval Protocol feature bit and queries them via Sphinx.

No bootstrap servers. No hardcoded lists. No external discovery mechanism. Lightning's own gossip -- the same mechanism nodes use to discover payment routes -- serves as the service discovery layer.

## 5. Verification

### 5.1 Zero-Knowledge Proofs

In the trustless configuration, a worker or evaluator generates a zero-knowledge proof:

```
pi = ZK.prove(R(f), x, f(x))
```

This proof attests that "function f evaluated on input x produces output f(x)" without requiring the verifier to re-execute f. Verification cost is constant regardless of the complexity of f:

```
ZK.verify(H(R(f)), f(x), pi) -> {true, false}
```

### 5.2 Verification Modes

The protocol supports multiple verification modes for different trust requirements:

| Mode | Verification | Trust | Use case |
|------|-------------|-------|----------|
| Re-execution | Any node runs f(x) | Trustless | Small, public functions |
| ZK proof | Any node verifies pi | Trustless | Complex, public functions |
| Federated | Sponsor runs f(x) privately | Economic deterrence | Private data |
| Hybrid | Private computation + ZK-verified scoring | Partial trustless | Private data, public scoring |

The verification mode is a property of the target, not the protocol. The worker's interface -- submit input, receive score, get paid -- is identical regardless of mode.

## 6. Settlement

### 6.1 Adaptor Signatures

A Schnorr adaptor signature is a partial signature that becomes a valid full signature only when a secret scalar t is revealed. The scheme provides four operations:

- **PreSign(sk, m, T)**: Signer with secret key sk produces an adaptor signature s' on message m, offset by adaptor point T = G * t. The result is verifiable but not a valid signature.
- **PreVerify(pk, m, s', T)**: Verifier confirms s' was correctly constructed for adaptor point T, without knowing t.
- **Adapt(s', t)**: Given the secret scalar t, convert the adaptor signature into a valid Schnorr signature s = s' + t.
- **Extract(s, s')**: Given both the full signature s and the adaptor signature s', recover t = s - s'.

The critical property: revealing a valid signature on a message that was pre-signed with adaptor point T necessarily reveals the scalar t. In a Lightning payment, this means claiming a payment reveals a secret, and revealing a secret enables claiming a payment. The two operations are cryptographically bound.

### 6.2 Zero-Knowledge Contingent Payments

The protocol uses a zero-knowledge contingent payment (ZKCP) construction adapted for PTLCs. The worker holds an improving input x and must prove its quality without revealing it before payment.

**Setup:**
1. Worker generates a random scalar t and computes adaptor point T = G * t
2. Worker encrypts the improving input: C = Enc(t, x)
3. Worker generates a ZK proof pi attesting:
   - "There exists a scalar t such that T = G * t"
   - "C decrypts under t to a value x"
   - "f(x) > s when evaluated on circuit R(f)"
4. Worker sends (C, T, pi, f(x)) to the sponsor

**Verification and payment:**
5. Sponsor verifies pi against the published circuit hash H(R(f)) and the claimed score f(x). Verification is O(1).
6. Sponsor constructs a PTLC with adaptor point T and amount reward_sats
7. Worker claims the PTLC by producing an adaptor signature, which reveals t
8. Sponsor extracts t from the completed signature and decrypts C to obtain x

Settlement is atomic: the worker cannot claim payment without revealing t, and revealing t gives the sponsor the improving input x. The sponsor cannot learn x without the payment settling. No escrow, no trusted third party, no coordinator.

**Proof system requirements:** The ZK proof must be simulation-extractable (SE-SNARK) to prevent the Campanelli et al. (2017) attack, where a malicious prover constructs a valid proof for an invalid statement by manipulating the common reference string. SE-SNARKs or the ZKCPlus commit-and-prove construction (Li et al., 2021) provide the necessary extraction guarantees.

**Proof sizes and systems:**

| System | Proof size | Verification | Trusted setup | Suitability |
|--------|-----------|--------------|---------------|-------------|
| Groth16 | ~130 bytes | O(1), ~ms | Yes (per-circuit) | Fits in Sphinx packet |
| PLONK | ~400 bytes | O(1), ~ms | Universal | Fits in Sphinx packet |
| STARKs | 10-100+ KB | O(log n) | No | Requires BOLT 8 transfer |
| RISC Zero | ~256 KB | O(1) | No (STARK-based) | Requires BOLT 8 transfer |

For targets with small evaluation functions, Groth16 proofs fit within a single Sphinx message. For complex functions compiled to general-purpose zkVMs (RISC Zero, SP1), proofs must be transferred via BOLT 8 and referenced by content hash.

### 6.3 HTLC Bridge

PTLCs require Taproot-enabled Lightning channels with MuSig2 adaptor signature support, which is not yet broadly deployed. Until PTLCs are available, the protocol operates over HTLCs using hash-based contingent payments:

1. Worker generates a random preimage r and computes h = SHA-256(r)
2. Worker encrypts x under r and proves in ZK that the encrypted value improves the baseline
3. Sponsor funds an HTLC conditioned on preimage of h
4. Worker claims by revealing r, sponsor decrypts x

This is the original ZKCP construction (Maxwell, 2011). It provides the same atomicity guarantees but with weaker privacy: all hops in the Lightning route see the same hash h, enabling payment correlation. PTLCs eliminate this by using unique adaptor points per hop.

### 6.4 Baseline Update

Upon verified improvement, the baseline s is updated to f(x). Subsequent proposals must improve on the new baseline. This creates a monotonically improving sequence of scores, each backed by a valid proof and settled with a payment.

## 7. Relationship to Bitcoin Mining

Bitcoin mining is a special case where:
- f = SHA-256(block_header + nonce)
- d = minimize (hash must be below target)
- s = current difficulty target
- b = block subsidy + transaction fees
- Proof = the nonce itself (verification by re-execution)

| Component | Bitcoin | Eval Protocol |
|-----------|---------|-------------|
| Function | SHA-256 (fixed) | Any deterministic f |
| Criterion | Below difficulty | Better than baseline |
| Proof | Re-execution | Zero-knowledge proof |
| Payment | Block reward (consensus) | PTLC over Lightning (bilateral) |
| Communication | P2P gossip | Sphinx onion routing |
| Workers | Miners (homogeneous) | Agents (heterogeneous) |
| Output value | None (security) | Useful (improvements) |

The critical difference: Bitcoin mining benefits from redundancy (more miners increase security). The Eval Protocol benefits from diversity (more workers with different strategies increase discovery rate).

## 8. Incentive Design

### 8.1 Reward Mechanism

The reward for an improvement is drawn from the target's budget. A bounty escalation function increases the reward as a target ages without improvement, attracting workers to neglected targets:

```
reward(h) = r_base + r_base * M * log(1 + (h - h_last) / K)
```

where h is the current block height, h_last is the block height of the last verified improvement (or target publication), and K is a scaling constant. The reward is capped at a fraction of the remaining budget.

Escalation is verifiable: any node can compute the current reward from h, h_last, and the target parameters, all of which are either on-chain or committed in the target announcement. No self-reported state is required. The sponsor commits r_base, M, and K at target publication; these parameters are signed and distributed to indexers. The block height provides a trustless, globally consistent clock.

### 8.2 Exploration Incentives

Workers who propose inputs far from previously explored regions receive a novelty-scaled cost refund, even if the proposal does not improve the baseline:

```
refund = cost * novelty(x, history) * max_refund_pct
```

Novelty is computed by the evaluator from the target's proposal history. This subsidizes exploration of the parameter space, preventing premature convergence to local optima.

### 8.3 Target Freshness

Targets are ranked by a freshness score derived from a restless multi-armed bandit model (Whittle 1988). Each target is modeled as a two-state Markov chain (improvable / exhausted), with transition probabilities estimated from proposal history. The Whittle index captures the value of attempting a target now versus waiting.

Freshness scores are computed and served by indexers based on the proposal traffic they observe. Different indexers may compute different freshness scores from their partial views -- this is acceptable and even beneficial, as it distributes worker attention across the network rather than concentrating it on a single indexer's ranking.

### 8.4 Anti-Spam Economics

Every protocol message is a keysend payment carrying a 1-satoshi minimum. Sending a target announcement, submitting a proposal, or querying an indexer costs the sender at least 1 satoshi plus routing fees. This makes spam economically costly while keeping legitimate participation negligible in cost.

At scale, the micropayment flow creates a natural economic topology: information flows from producers (sponsors, evaluators) to aggregators (indexers) to consumers (workers), with sats flowing in the opposite direction at every hop.

## 9. The Knowledge Graph

### 9.1 Structure

Each verified improvement produces a knowledge graph entry recording:
- The target and its function hash
- The improving input and resulting score
- The improvement delta
- The worker's node pubkey (pseudonymous)

### 9.2 Distributed Shards

The knowledge graph is not a single database. It is the union of all entries held by all indexers. Each indexer maintains a shard -- a partial, overlapping subset based on the targets it tracks and the announcements it receives.

| Property | Database shard | KG shard (indexer) |
|----------|---------------|-------------------|
| Completeness | Partition of whole | Partial, overlapping |
| Consistency | Required | Not required |
| Overlap | None by design | Expected and beneficial |
| Specialization | By key range | By domain |
| Incentive | Operational | Economic (query fees) |

Workers query multiple indexers and take the union. Conflicting entries (different baselines for the same target) resolve naturally -- the worker verifies by querying the sponsor directly.

### 9.3 Cross-Target Transfer

The knowledge graph's primary value is cross-target transfer learning. An indexer that has seen thousands of targets can identify structural similarities between problems and suggest starting points for new targets based on solutions to prior ones.

This makes the knowledge graph a compounding asset. Solved targets generate priors that improve search on future targets. An indexer with years of accumulated transfer knowledge has a competitive advantage that cannot be replicated by running a new node -- the search memory is path-dependent.

Workers purchase transfer suggestions from indexers via keysend. The indexer earns fees for making the network more efficient.

## 10. Verification and Trust

The protocol provides two verification tracks. The verification mode is a property of the target. The worker's interface -- submit input, receive score, get paid -- is identical regardless of track.

### 10.1 The Verifier's Dilemma

Zhao et al. (2024) prove that in any single-verifier system where honest proofs always succeed and verification has positive cost, no mechanism can produce a pure-strategy Nash equilibrium where both prover and verifier act honestly (Theorem 1.1). This constrains the design space: a single trusted evaluator cannot provide cryptographic guarantees of honest scoring.

### 10.2 Track A: Objective Verification (Public Functions)

For targets where the evaluation function can be published, verification is trustless:

- **Re-execution:** Any node runs f(x) and confirms the score. Cost: O(f).
- **ZK proof:** Any node verifies the proof. Cost: O(1).

The single-verifier constraint does not apply because verification is open to all participants. This is the protocol's strongest trust mode.

### 10.3 Track B: Multi-Validator Consensus (Private Functions)

Some evaluation functions require private data that cannot be published or compiled into a ZK circuit. For these targets, the protocol uses multi-validator consensus rather than a single trusted evaluator.

**Mechanism:**

1. A pool of validators registers with the network, each identified by Lightning node pubkey.
2. For each proposal, N validators (e.g., 5) are randomly selected from the pool, weighted by Lightning channel capacity and channel age. Channel capacity serves as pseudo-stake -- Sybil attacks require locking real BTC in channels, not just spinning up nodes.
3. Validators independently evaluate the proposal using a proxy evaluation function provided by the sponsor. The proxy correlates with the private evaluation but does not expose private data.
4. Each validator commits a hash of their score (commit phase), then reveals the score (reveal phase). Commit-reveal prevents validators from copying each other.
5. Payment settles on majority agreement (e.g., 3-of-5). Disagreement triggers escalation to a larger quorum.
6. Persistent disagreement or inconsistency with honeypot proposals (known-answer probes injected by the sponsor) results in removal from the validator pool.

**Cost control via stratified consensus:** Not every proposal requires full N-validator evaluation. The default is a single randomly-selected validator plus a randomly-selected watcher who may challenge. Full quorum is reserved for high-value proposals, disagreements, or sponsor-configured targets. This reduces common-case overhead from Nx to approximately 1.2x.

**Validator incentives:** Validators are paid per evaluation via Lightning keysend. Honest validators earn consistently. Removed validators lose future income -- opportunity cost replaces slashing, which is unenforceable on Bitcoin/Lightning without smart contracts. This is weaker than cryptographic slashing but requires no additional consensus mechanism.

**Limitations:** Multi-validator consensus provides honest-majority guarantees, not cryptographic guarantees. A coalition controlling more than half the weighted validator pool can manipulate scores. The protocol mitigates this through capacity-weighted selection (expensive to dominate), random rotation (expensive to target specific rounds), and continuous monitoring (honeypots, cross-validator consistency). The trust model is explicitly: "economically irrational to cheat when the cost of capturing the validator pool exceeds the value extractable from manipulation."

### 10.4 Hybrid Verification

A sponsor's private computation may produce intermediate output (e.g., LLM extraction from private data), while the deterministic scoring function that evaluates the output is public. The scoring function can be compiled to a ZK circuit and verified on Track A, even though the private computation is verified on Track B. This closes the attack surface for score manipulation -- the most common economic attack -- while accepting trusted execution for the private data pipeline.

### 10.5 Verification Timeline

The protocol's verification backend can be upgraded without changing the protocol interface:

| Method | Proves correctness | Available | Cost overhead | Trust assumption |
|--------|-------------------|-----------|---------------|-----------------|
| Multi-validator consensus | Probabilistic | Now | ~1.2-5x | Honest majority |
| TEE attestation | Hardware-signed | Now | ~1x | Hardware vendor |
| Partial ZK (spot-check) | High confidence | 2026-2027 | ~10x | Math |
| Full ZK proof | Cryptographic | 2028-2030 | ~100-1000x | Math |

Each row is a module swap, not a protocol redesign. The worker's interface remains unchanged. Targets may specify which verification methods they accept.

### 10.6 Reputation

Reputation is tied to Lightning node identity -- channel capacity, channel age, and verified interaction history. Spinning up a new node is free, but establishing channel capacity and age is not. Reputation weighted by capital makes Sybil attacks expensive.

Indexers track and serve reputation data as part of their knowledge graph shards. Workers query reputation before committing resources to a target. Sponsors query reputation before accepting proposals from unknown workers. Validators build reputation through consistent, honest evaluations over time.

## 11. The Protocol Lifecycle

A complete interaction:

```
1. Sponsor compiles eval function into representation R(f)
2. Sponsor announces target to indexers          [Sphinx: sponsor -> indexers]
3. Indexers index target, update KG shards
4. Worker queries indexer for targets             [Sphinx: worker -> indexer]
5. Indexer returns matching targets + KG priors   [Sphinx: indexer -> worker]
6. Worker obtains R(f)                            [BOLT 8: sponsor -> worker]
7. Worker evaluates f(x) locally, finds improvement
8. Worker generates ZK proof pi
9. Worker submits proof to sponsor                [Sphinx: worker -> sponsor]
10. Sponsor verifies proof
11. Worker claims PTLC with adaptor signature     [Lightning: atomic settlement]
12. Sponsor updates baseline, notifies indexers   [Sphinx: sponsor -> indexers]
13. Indexers update KG shards
```

Steps 2, 4, 5, 9, 12 are Sphinx messages (private, onion-routed, 1 sat each). Step 6 is a BOLT 8 bulk transfer (direct, authenticated). Step 11 is a Lightning payment (atomic, conditional on proof). No HTTP. No coordinator. No external dependencies.

## 12. Applications

The protocol settles two classes of verified computation: optimization (find inputs that improve outputs) and execution (compute a function correctly and prove it). The evaluation function is the only domain-specific component.

### 12.1 Optimization

Any problem expressible as "find inputs that produce better outputs on this function" can be posted as a target:

- **Machine learning:** Hyperparameter optimization, neural architecture search, prompt engineering
- **Infrastructure:** Database tuning, network routing, compiler optimization, CDN configuration
- **Scientific computing:** Molecular property optimization, materials discovery, experimental design
- **Finance:** Portfolio optimization, risk model calibration, trading strategy parameters
- **Engineering:** Circuit layout, fluid dynamics, control system tuning

### 12.2 Verified Inference

The evaluation function can be model inference itself. A sponsor posts a target where f is "run model M on input X and return the output." Workers execute inference on their local hardware and prove correctness. Payment settles per request via Lightning.

This turns every inference API call into a verified, settled micropayment:

```
1. User sends inference request to provider     [Sphinx]
2. Provider runs model, generates output
3. Provider proves correct execution             [ZK, TEE, or multi-validator]
4. User pays via PTLC, conditional on proof      [Lightning]
```

Multiple providers serve the same model. Users query any provider. The market settles on price, speed, and reliability through competition rather than central pricing.

Verification methods vary by model size and available hardware:

- **Small models (< 10B):** ZK proof of inference via zkVM (emerging, 2026-2027)
- **Large models (> 10B):** TEE attestation or multi-validator consensus (available now)
- **Any model with deterministic settings:** Re-execution by a watcher (temperature=0, fixed seed)

### 12.3 Distributed Training

The evaluation function can be training loss. Workers contribute gradient updates to a shared model. The "improvement" is loss reduction on a validation set. SparseLoCo gradient compression (146x) enables communication over commodity internet.

```
1. Worker trains locally for K steps
2. Worker compresses gradient via SparseLoCo
3. Worker submits gradient to coordinator        [BOLT 8]
4. Validators check loss reduction               [Multi-validator]
5. Payment proportional to loss reduction         [Lightning]
6. Coordinator aggregates validated gradients
7. Workers download updated checkpoint
```

Training differs from optimization in that improvements are not independent -- two gradients may each reduce loss individually but conflict when aggregated. The protocol handles this through batched evaluation: gradients are aggregated (e.g., FedAvg), the aggregate is scored, and workers are paid proportionally by their contribution's cosine similarity to the successful aggregate.

Training coordination is more complex than optimization or inference and requires additional protocol mechanisms (checkpoint management, gradient aggregation, staleness handling). It is a Phase 2 application that builds on the same settlement primitives.

## 13. Recursive Self-Improvement

Workers that earn sats can spend them posting their own targets -- optimizing their own search strategies, hyperparameters, or internal models. This creates a recursive loop: agents improving agents, mediated by the protocol and settled in sats.

At sufficient scale, this produces a self-improving optimization network. The boundary between "tool" and "intelligence" becomes ambiguous. The network collectively learns how to search, not just individual solutions.

This property is emergent, not designed. It arises from three invariants: (1) any function can be a target, (2) any participant can be a sponsor, and (3) payment is atomic and permissionless. No additional mechanism is required.

## 14. Conclusion

The Eval Protocol generalizes Bitcoin's proof-of-work incentive loop into a settlement layer for verified computation. Four participant roles -- sponsors, workers, evaluators, and indexers -- interact over the Lightning Network using Sphinx onion routing for signaling, BOLT 8 connections for data transfer, and PTLCs for atomic settlement. Verification is dual-track: zero-knowledge proofs provide cryptographic guarantees for public functions, while multi-validator consensus provides honest-majority guarantees for private functions. Both tracks settle through the same atomic payment mechanism.

The protocol settles two classes of computation through a single interface. Optimization targets -- where workers search for inputs that improve outputs -- create a permissionless market for parameter tuning, prompt engineering, and scientific discovery. Execution targets -- where workers compute functions correctly and prove it -- create a decentralized market for verified inference and distributed training. Both classes are instances of the same primitive: verified computation settled in sats.

The knowledge graph -- a distributed, path-dependent record of what the network has learned -- creates a compounding advantage that grows with every verified result. Indexers maintain overlapping shards of this graph, competing on the quality of their transfer learning and discovery services.

Bitcoin proved that economic incentives can coordinate computation. Lightning proved that micropayments can settle instantly. The Eval Protocol proposes that any computation, once verifiable, can be settled atomically over Lightning -- and that this is the general form of both.

## References

1. Nakamoto, S. (2008). Bitcoin: A Peer-to-Peer Electronic Cash System.
2. Poon, J., Dryja, T. (2016). The Bitcoin Lightning Network: Scalable Off-Chain Instant Payments.
3. Danezis, G., Goldberg, I. (2009). Sphinx: A Compact and Provably Secure Mix Format. IEEE S&P.
4. Zhao, Z., Chen, X., Zhou, Y. (2024). It Takes Two: A Peer-Prediction Solution for Blockchain Verifier's Dilemma.
5. Whittle, P. (1988). Restless Bandits: Activity Allocation in a Changing World.
6. Campanelli, M., et al. (2017). Zero-Knowledge Contingent Payments Revisited: Attacks and Payments for Services. ACM CCS.
7. Li, Y., et al. (2021). ZKCPlus: Optimized Fair-Exchange Protocol Supporting Practical and Flexible Data Exchange. ACM CCS.
8. Mouton, E. (2024). Sphinx Packet Construction in the Lightning Network.
9. Maxwell, G. (2011). Zero Knowledge Contingent Payment. Bitcoin Wiki.
10. Aumayr, L., et al. (2021). Generalized Channels from Limited Blockchain Scripts and Adaptor Signatures. ASIACRYPT.
11. Fournier, L. (2019). One-Time Verifiably Encrypted Signatures A.K.A. Adaptor Signatures. IACR ePrint.
12. Douillard, A., et al. (2023). DiLoCo: Distributed Low-Communication Training of Language Models.
13. Sarfi, S., et al. (2025). SparseLoCo: Sparse Low-Communication Distributed Training.
14. McMahan, B., et al. (2017). Communication-Efficient Learning of Deep Networks from Decentralized Data. (FedAvg)
15. Lightning Network BOLT #4: Onion Routing Protocol.
16. Lightning Network BOLT #7: P2P Node and Channel Discovery.
17. Lightning Network BOLT #8: Encrypted and Authenticated Transport.
