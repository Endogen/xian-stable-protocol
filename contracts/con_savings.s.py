# Virtual shares and assets (ERC-4626 style offset). They price an empty vault
# at one asset per share and absorb assets that arrive without a depositor, so a
# donation cannot inflate the share price against the next depositor and the
# first depositor cannot claim assets held before any deposit.
DECIMAL_SCALE = 10**30
VIRTUAL_UNITS = 10**18  # 10**-12 assets and shares, expressed in 10**-30 units

balances = Hash(default_value=0)
approvals = Hash(default_value=0)
metadata = Hash(default_value=None)

share_supply = Variable()
stable_token_contract = Variable()
governor = Variable()
proposed_governor = Variable()

DepositEvent = LogEvent(
    "Deposit",
    {
        "account": {"type": str, "idx": True},
        "assets": (int, decimal),
        "shares": (int, decimal),
    },
)

WithdrawEvent = LogEvent(
    "Withdraw",
    {
        "account": {"type": str, "idx": True},
        "assets": (int, decimal),
        "shares": (int, decimal),
    },
)

TransferEvent = LogEvent(
    "Transfer",
    {
        "from": {"type": str, "idx": True},
        "to": {"type": str, "idx": True},
        "amount": (int, decimal),
    },
)

ApproveEvent = LogEvent(
    "Approve",
    {
        "owner": {"type": str, "idx": True},
        "spender": {"type": str, "idx": True},
        "amount": (int, decimal),
    },
)

GovernanceTransferStartedEvent = LogEvent(
    "GovernanceTransferStarted",
    {
        "current_governor": {"type": str, "idx": True},
        "proposed_governor": {"type": str, "idx": True},
    },
)

GovernanceTransferredEvent = LogEvent(
    "GovernanceTransferred",
    {
        "previous_governor": {"type": str, "idx": True},
        "new_governor": {"type": str, "idx": True},
    },
)


@construct
def seed(
    stable_token_contract_name: str,
    token_name: str = "Stable Savings Share",
    token_symbol: str = "xSAVE",
    token_logo_url: str = "",
    token_logo_svg: str = "",
    token_website: str = "",
    governor_address: str = None,
):
    assert isinstance(stable_token_contract_name, str) and stable_token_contract_name != "", "stable_token_contract_name must be non-empty."
    assert isinstance(token_name, str) and token_name != "", "token_name must be non-empty."
    assert isinstance(token_symbol, str) and token_symbol != "", "token_symbol must be non-empty."
    assert isinstance(token_logo_url, str), "token_logo_url must be a string."
    assert isinstance(token_logo_svg, str), "token_logo_svg must be a string."
    assert isinstance(token_website, str), "token_website must be a string."

    resolved_governor = governor_address
    if resolved_governor is None or resolved_governor == "":
        resolved_governor = ctx.caller

    require_account(resolved_governor)

    stable_token_contract.set(stable_token_contract_name)
    governor.set(resolved_governor)
    proposed_governor.set(None)
    share_supply.set(0)

    metadata["token_name"] = token_name
    metadata["token_symbol"] = token_symbol
    metadata["token_logo_url"] = token_logo_url
    metadata["token_logo_svg"] = token_logo_svg
    metadata["token_website"] = token_website
    metadata["total_supply"] = 0


def stable_token():
    return importlib.import_module(stable_token_contract.get())


def require_account(account: str):
    assert isinstance(account, str) and account != "", "Account must be non-empty."
    key = account.strip()
    if len(key) != 64 or account == key.lower():
        return
    for character in key:
        if character not in "0123456789abcdefABCDEF":
            return
    assert False, "Account key must use canonical lowercase hex."


def require_governor():
    assert ctx.caller == governor.get(), "Only governor can call."


def current_share_supply():
    supply = share_supply.get()
    if supply is None:
        return 0
    return supply


def current_total_assets():
    return stable_token().balance_of(address=ctx.this)


@export
def governor_of():
    return governor.get()


@export
def start_governance_transfer(new_governor: str):
    require_governor()
    require_account(new_governor)
    proposed_governor.set(new_governor)
    GovernanceTransferStartedEvent(
        {
            "current_governor": governor.get(),
            "proposed_governor": new_governor,
        }
    )


@export
def accept_governance():
    pending = proposed_governor.get()
    assert pending is not None and pending != "", "No governance transfer pending."
    assert ctx.caller == pending, "Only proposed governor can accept."
    previous = governor.get()
    governor.set(pending)
    proposed_governor.set(None)
    GovernanceTransferredEvent(
        {
            "previous_governor": previous,
            "new_governor": pending,
        }
    )


@export
def total_supply():
    return current_share_supply()


@export
def total_assets():
    return current_total_assets()


@export
def balance_of(address: str):
    return balances[address]


@export
def allowance(owner: str, spender: str):
    return approvals[owner, spender]


def scaled_units(value: Any):
    # Scale the integer and fractional parts separately to avoid decimal overflow.
    whole = int(value)
    return whole * DECIMAL_SCALE + int((value - whole) * DECIMAL_SCALE)


def adjusted_units(value: Any):
    return scaled_units(value) + VIRTUAL_UNITS


def convert(amount: Any, numerator: Any, denominator: Any):
    # Keep the intermediate product exact and round down only once.
    units = mul_div_floor(scaled_units(amount), adjusted_units(numerator), adjusted_units(denominator))
    return units / DECIMAL_SCALE


@export
def share_price():
    return adjusted_units(current_total_assets()) / adjusted_units(current_share_supply())


@export
def preview_deposit(assets: Any):
    assert isinstance(assets, (int, decimal)), "assets must be numeric."
    assert assets > 0, "assets must be positive."

    return convert(assets, current_share_supply(), current_total_assets())


@export
def preview_redeem(shares: Any):
    assert isinstance(shares, (int, decimal)), "shares must be numeric."
    assert shares > 0, "shares must be positive."

    supply = current_share_supply()
    assert supply > 0, "No shares exist."
    return convert(shares, current_total_assets(), supply)


@export
def deposit(assets: Any):
    assert isinstance(assets, (int, decimal)), "assets must be numeric."
    assert assets > 0, "assets must be positive."

    shares = preview_deposit(assets=assets)
    assert shares > 0, "Deposit would mint zero shares."
    stable_token().transfer_from(amount=assets, to=ctx.this, main_account=ctx.caller)
    balances[ctx.caller] += shares
    share_supply.set(current_share_supply() + shares)
    metadata["total_supply"] = current_share_supply()

    DepositEvent({"account": ctx.caller, "assets": assets, "shares": shares})
    TransferEvent({"from": "mint", "to": ctx.caller, "amount": shares})
    return shares


@export
def withdraw(shares: Any):
    assert isinstance(shares, (int, decimal)), "shares must be numeric."
    assert shares > 0, "shares must be positive."
    assert balances[ctx.caller] >= shares, "Not enough shares."

    assets = preview_redeem(shares=shares)
    balances[ctx.caller] -= shares
    share_supply.set(current_share_supply() - shares)
    metadata["total_supply"] = current_share_supply()
    stable_token().transfer(amount=assets, to=ctx.caller)

    WithdrawEvent({"account": ctx.caller, "assets": assets, "shares": shares})
    TransferEvent({"from": ctx.caller, "to": "burn", "amount": shares})
    return assets


@export
def transfer(amount: Any, to: str):
    assert isinstance(amount, (int, decimal)), "amount must be numeric."
    assert amount > 0, "Cannot transfer non-positive balances."
    require_account(to)
    assert balances[ctx.caller] >= amount, "Not enough balance."

    balances[ctx.caller] -= amount
    balances[to] += amount
    TransferEvent({"from": ctx.caller, "to": to, "amount": amount})


@export
def approve(amount: Any, to: str):
    assert isinstance(amount, (int, decimal)), "amount must be numeric."
    assert amount >= 0, "Cannot approve negative balances."
    require_account(to)

    approvals[ctx.caller, to] = amount
    ApproveEvent({"owner": ctx.caller, "spender": to, "amount": amount})
    return approvals[ctx.caller, to]


@export
def transfer_from(amount: Any, to: str, main_account: str):
    assert isinstance(amount, (int, decimal)), "amount must be numeric."
    assert amount > 0, "Cannot transfer non-positive balances."
    require_account(to)
    require_account(main_account)
    assert approvals[main_account, ctx.caller] >= amount, "Not enough approved balance."
    assert balances[main_account] >= amount, "Not enough balance."

    approvals[main_account, ctx.caller] -= amount
    balances[main_account] -= amount
    balances[to] += amount
    TransferEvent({"from": main_account, "to": to, "amount": amount})


@export
def change_metadata(key: str, value: Any):
    require_governor()
    assert isinstance(key, str) and key != "", "key must be non-empty."
    assert key != "total_supply", "total_supply is managed by the contract."
    metadata[key] = value
