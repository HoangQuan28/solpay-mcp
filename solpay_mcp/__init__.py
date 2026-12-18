"""Local x402 v2 spending gate and MCP stdio bridge for Solana USDC."""

from __future__ import annotations

import os

__version__ = "0.1.0"

# Built-in local demo x402 API, served by `solpay-mcp serve` on 127.0.0.1:8790.
# Override with the SOLPAY_BASE_URL env var or the --base-url CLI flag.
DEFAULT_BASE_URL = "http://127.0.0.1:8790/demo-api"


def csv_env(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    """Parse a comma-separated env var into a tuple, or return default if unset."""
    if name not in os.environ:
        return default
    return tuple(x.strip() for x in os.environ[name].split(",") if x.strip())


def default_base_url() -> str:
    """Return the effective base URL: SOLPAY_BASE_URL if set, else the local demo API."""
    raw = os.getenv("SOLPAY_BASE_URL", "").strip()
    return raw.rstrip("/") if raw else DEFAULT_BASE_URL
SOLANA_MAINNET_CAIP2 = "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"
SOLANA_USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
PAYAI_SOLANA_FEE_PAYER = "CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww"
BASE_MAINNET_CAIP2 = "eip155:8453"
BASE_USDC_ASSET = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
DEFAULT_SOLANA_PAY_TO = "81dWzjbtRkar4NaaPYrj9iVgi9RoYEz4ukoKWsxDfWL9"
DEFAULT_EVM_PAY_TO = "0x30b8c11f92411b9cabba31a8182b079b22ed9cc7"
