# xian-stable-protocol

`xian-stable-protocol` is a Xian-native redesign of the original
`rubixdao` stablecoin prototype. It implements an overcollateralized
CDP-style stablecoin with a savings vault, a peg-stability module, an
on-chain oracle, and an executable bootstrap path that wires the system
into the Xian stack.

## Protocol Shape

```mermaid
flowchart LR
  Collateral["Collateral token"] --> Vaults["con_vaults"]
  Vaults --> Stable["con_stable_token"]
  Oracle["con_oracle"] --> Vaults
  Stable --> Savings["con_savings"]
  Stable --> PSM["con_psm"]
  Reserve["Reserve token"] --> PSM
  Vaults --> Treasury["Treasury or savings route"]
  PSM --> Treasury
  Governance["governance"] --> Vaults
  Governance --> Oracle
  Governance --> Savings
  Governance --> PSM
```

## Status

Strong reference implementation with a real Xian-stack bootstrap path.
**Not** a fully automated production protocol. The main remaining
hardening work is tracked in [docs/ROADMAP.md](docs/ROADMAP.md).

Production requires accepting, implementing and validating a stronger oracle
protocol. The proposed
[Oracle Authorization V2 acceptance gates](https://github.com/xian-technology/xian-meta/blob/main/docs/ORACLE_AUTHORIZATION_V2.md#acceptance-gates)
are design requirements, not an implemented, enabled or production-approved
feature. Existing baseline tests do not validate that proposal.

## Quick Start

```bash
uv sync --locked --group dev --group deploy
uv run --group deploy pytest -q
uv run --group deploy python scripts/bootstrap_protocol.py --no-start-governance-handoff
```

The bootstrap script:

- deploys `con_stable_token`, `con_oracle`, `con_savings`, `con_vaults`,
  and `con_psm` if they are missing
- optionally deploys sample `con_collateral_token` and
  `con_reserve_token` contracts for local or staging use
- enables `con_vaults` and `con_psm` as stable-token controllers
- configures oracle reporters and an initial price feed
- sets fee-routing addresses on `con_vaults` and `con_psm`
- seeds a default vault type only when one does not already exist
- starts protocol governance handoff by default unless explicitly disabled
- simulates writes and supplies the estimated chi plus the SDK margin;
  explicit budgets are available for profiles without readonly simulation
- requires immutable chain `time_checkpoints` protocol 1 with an active node keeper
- validates that user-deployed contract names start with `con_`

The operator wallet must match the configured initial governor during
bootstrap. After handoff begins, further governance-managed changes go
through the chain `governance` contract. If handoff was skipped for local
testing, start it later with:

```bash
uv run --group deploy python scripts/bootstrap_protocol.py
```

This only *starts* transfer to the chain `governance` contract.
Acceptance still happens through ordinary governance proposals that call
`accept_governance()` on each protocol contract.

Full operator guidance is in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Principles

The protocol keeps the original high-level model:

- overcollateralized vaults mint a stable asset
- vault debt accrues a stability fee
- protocol fees can be routed into a savings pool
- unsafe vaults can be liquidated quickly or auctioned
- governance changes execute through Xian's `validators` and
  `governance` contracts
- a peg-stability module offers direct mint and redeem flows against
  reserve assets

Token and savings-share destinations that are 64-character hexadecimal account
keys must use lowercase. Transfers, minting, approvals and authority changes
reject uppercase letters or surrounding whitespace in keys before changing
balances. Named contract destinations retain their exact spelling.

Collateral and PSM reserve deposits must transfer exactly the requested amount
into protocol custody. The contracts verify the balance increase before
crediting collateral or minting stable tokens. Fee-on-transfer and no-op tokens
are rejected atomically rather than creating debt against unreceived assets.
Reserve payouts, including fees, and collateral releases must debit custody
and credit the recipient by exactly the quoted amount. If either balance
differs, the whole transaction reverts. A fully repaid vault can be closed
after all collateral has been withdrawn.

But the contracts are intentionally **not** a literal port. They were
redesigned for current Xian / Contracting patterns:

- standard token approvals use a dedicated `approvals` hash
- contracts emit structured `LogEvent`s for indexers and explorers
- the debt engine uses per-type rate accumulators and debt shares
  instead of per-vault ad hoc debt math
- governance is explicit and delayed instead of implicit owner backdoors
- liquidation supports partial cure, auction cancellation, and owner
  cure flows
- auction settlement records bad debt honestly when collateral cannot
  cover system debt
- a surplus buffer and recapitalization path keep protocol losses
  explicit

Liquidation auctions have a reserve: the opening bid must repay the vault's
debt, or, when the collateral is worth less, at least the oracle value of the
collateral minus the liquidation bonus. An auction that ends without bids can
be restarted by anyone with `restart_auction(vault_id)`; it keeps the debt
snapshot and runs for another `auction_duration_seconds`.

The savings vault prices shares with a small virtual share/asset offset
(ERC-4626 style), so direct donations cannot inflate the share price against
the next depositor and the first depositor cannot claim assets that arrived
before any deposit. Deposit and redemption previews use exact integer units
and round down once at 30 decimal places. A first deposit into an empty vault
mints one share per asset, including the smallest fixed-decimal unit.
Vault fee income and swept surplus go to `con_savings`
only while it has depositors; otherwise they go to the treasury (or the
governor). `set_savings_contract` accepts only contracts that export
`total_supply`.

Recapitalization accepts only existing vault types. Inactive types can still
receive recapitalization so disabling new borrowing does not prevent recovery.

## Required Wiring

The protocol is not correctly wired unless fee destinations are
configured. The minimum required relationships:

```python
con_stable_token.set_controller(account='con_vaults', enabled=True)
con_stable_token.set_controller(account='con_psm',    enabled=True)

con_vaults.set_savings_contract(target_contract='con_savings')
con_vaults.set_treasury_address(address='treasury')
con_psm.set_treasury_address(address='treasury')
```

If `con_vaults` has no `savings_contract` (or the savings vault has no
depositors) and no `treasury_address`, or
`con_psm` has no `treasury_address`, fees fall back to the current
governor. That is valid contract behavior but not the intended
production setup.

Day-2 governance-managed surface includes:

- `con_vaults.set_vault_type_auction_config(...)`
- `con_vaults.set_vault_type_surplus_buffer_bps(...)`
- `con_vaults.set_savings_contract(...)`
- `con_vaults.set_treasury_address(...)`
- `con_vaults.claim_refund(...)`
- `con_vaults.liquidate_fast(...)`
- `con_psm.set_treasury_address(...)`
- `con_psm.get_state()`

## Key Directories

- `contracts/` — protocol contracts:
  - `con_stable_token.s.py` — controller-minted fungible stable asset.
  - `con_oracle.s.py` — governed multi-reporter oracle with freshness and
    quorum controls.
  - `con_savings.s.py` — share-based savings vault whose share price
    increases when fees are routed in.
  - `con_vaults.s.py` — CDP engine: vault types, borrowing, debt-share
    accrual, partial liquidation, auctions, and bad-debt handling.
  - `con_psm.s.py` — peg-stability module that mints and redeems against
    reserve assets with configurable fees.
  - `members_harness.s.py`, `governance_harness.s.py` — local test
    harnesses for membership and governance.
- `scripts/` — `bootstrap_protocol.py` and helpers.
- `tests/` — contract tests using the local `contracting` runtime.
- `docs/` — architecture, deployment, and roadmap.

## Canonical Contract Names

Current Xian submission rules require user-deployed contracts to start
with `con_`. The bootstrap defaults therefore use:

- `validators`, `governance` — chain-managed
- `con_stable_token`, `con_oracle`, `con_savings`, `con_vaults`,
  `con_psm` — protocol contracts
- `con_collateral_token`, `con_reserve_token` — local / staging samples

## Xian Stack Integration

This repository owns the stable-protocol contract bundle and post-genesis
bootstrap flow:

- `contract-bundle.json` is the hash-pinned deployment bundle for this repo.
- `scripts/bootstrap_protocol.py` is the canonical operator bootstrap script.
- `xian-cli` can validate the bundle and submit contract source, but it does
  not catalog or install products.

Run the bootstrap after the target network is deployed and healthy. Network
manifests and node setup stay in `xian-configs`; protocol deployment stays here.

## Bootstrap validation

The bootstrap validates `contract-bundle.json` before connecting to the node,
loads the verified sources once, and follows the bundle's deployment order.
Use `--bundle` to select another validated bundle. Product-specific
constructor settings remain in the bootstrap script. The `deploy` group uses
the sibling CLI for shared validation and the sibling Python SDK for submission.
Each write requires a successful finalized receipt before bootstrap continues.
Check the receipt of an unresolved transaction before rerunning bootstrap.

Every deployment and configuration write supplies its simulated chi plus the SDK
margin. Set `XIAN_STABLE_DEPLOY_CHI` or `XIAN_STABLE_TX_CHI` only for a profile
without readonly simulation; a fixed budget pays half of the chi it leaves unused.
Sample tokens reuse the validated stable-token source.

## Validation

```bash
uv sync --locked --group dev --group deploy
uv run --group deploy pytest -q
```

The tests cover:

- stable-token controller and allowance flows
- weighted governance using Xian governance semantics
- oracle reporter, quorum, medianization, and freshness behavior
- savings share accounting (deposits that round to zero shares are rejected
  before moving assets; donations cannot inflate shares against later
  depositors)
- vault creation, closing, fee accrual, collateral withdrawals, and
  debt-share accounting (stability-fee changes accrue the old rate first,
  so a new fee applies only from the change time)
- partial liquidation and owner-cured auctions
- liquidation auctions with reserve bids, restart after an auction ends
  without bids, bid extension, bidder refunds, bad-debt accounting, and
  recapitalization
- PSM mint and redeem flows

## Dependency Note

The protocol tests use the sibling `xian-contracting` checkout configured in
`tool.uv.sources`. The standard local client runs the contracts on the V2 VM.

The tests also load the canonical `contracts/time_checkpoints.s.py` source from
the sibling `xian-configs` checkout. Clone `xian-configs` beside this repository
before running the suite, as CI does. Set `XIAN_CONFIGS_DIR` when using a
specific configs checkout in another location. The fixtures execute that real
chain service to verify successor-time behavior.

The optional `deploy` dependency group resolves `xian-py` from the
sibling workspace checkout so the bootstrap script exercises the same
SDK revision the rest of the Xian stack is using.

## Related Docs

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — major components and dependency direction
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) — operator deployment guide
- [docs/ROADMAP.md](docs/ROADMAP.md) — production-hardening work
- [`../xian-configs/README.md`](../xian-configs/README.md) — network manifests and templates
- [`../xian-cli/README.md`](../xian-cli/README.md) — operator CLI

## Debt and auction clocks

New draws, fee-policy changes, auction openings/restarts, and qualifying bid
extensions request an immutable successor-height clock from the chain's
`time_checkpoints` contract. This prevents a stale first header after an idle
period from consuming a newly created interest period or auction window.
The node processes at most 32 requests before paid transactions in each block.
If the queue is busy, the clock remains pending until a later block serves it.

A new draw is immediately minted and owed in full, including for collateral
ratios, debt ceilings, repayment and liquidation. It earns no interest before
its anchor. Each vault type has one unresolved draw group; same-height draws
coalesce. A later-height draw waits if that group's anchor is still pending.
Existing debt continues earning the old fee until a fee change's anchor; then
the captured new fee applies. Same-height fee changes coalesce to the last
requested rate. Pure views project ready anchors without requiring a write.

An auction's `auction_opened_at` and `auction_end_time` are `None` while its
opening clock is pending. A pending extension also makes the end time `None`.
Bids preserve their normal amounts, refunds and permissions, while settlement
requires a resolved deadline. Opening/restart captures the configured duration.
Each qualifying bid captures its extension; same-height additive extensions
are retained even when governance changes the policy. The final deadline is
at least the successor clock plus the full newly promised extension interval.
If an earlier extension is still pending, a later-height qualifying bid waits
rather than overwriting it.

Native fixed decimals have 30 fractional digits. Live debt consists of normalized
shares plus an explicitly owned normalization remainder (`debt_carry`). A draw
smaller than one share remains fully owed and cannot block the vault type.
Sub-share carry does not separately earn unrepresentable interest until it is
folded into shares on a vault write. Archived groups can contain signed
allocation components; an actual vault write normalizes its full owed debt into
floor shares and a nonnegative carry. Type totals change only by exact owner
deltas, and never independently normalize aggregate carry. Positive debt is
never silently forgiven as dust. Full repayment removes all shares, carry and
principal, and only principal repayment burns tokens.

## Hybrid Xian accounts

The deployment owner can be loaded from an encrypted Xian active credential. Set `XIAN_ACTIVE_BACKUP_FILE`, `XIAN_BACKUP_PASSWORD` and the intended `XIAN_CHAIN_ID`, and clear `XIAN_WALLET_PRIVATE_KEY`. The bootstrap uses this same owner for each transaction in the bundle.

For a historical credential without a wire-policy marker, set `XIAN_ACCOUNT_POLICY_VERSION` to the confirmed chain policy (`1` or `2`). A native credential generated for policy 2 carries its own marker. Keep the offline master and recovery material separate from the active signer.
