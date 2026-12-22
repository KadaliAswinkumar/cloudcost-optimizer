"""Rough on-demand prices (USD, us-east-1 / ap-south-1 Linux) for savings estimates."""

from __future__ import annotations

from typing import Dict, Tuple

HOURS_PER_MONTH = 730

# Hourly price of the ".large" size per family; other sizes scale linearly.
_LARGE_HOURLY: Dict[str, float] = {
    "t2": 0.0928, "t3": 0.0832, "t3a": 0.0752, "t4g": 0.0672,
    "m4": 0.10, "m5": 0.096, "m5a": 0.086, "m6i": 0.096, "m6a": 0.0864, "m6g": 0.077, "m7i": 0.1008, "m7g": 0.0816,
    "c4": 0.10, "c5": 0.085, "c5a": 0.077, "c6i": 0.085, "c6a": 0.0765, "c6g": 0.068, "c7i": 0.0893, "c7g": 0.0725,
    "r4": 0.133, "r5": 0.126, "r5a": 0.113, "r6i": 0.126, "r6a": 0.1134, "r6g": 0.1008, "r7i": 0.1323, "r7g": 0.1071,
}
_SIZE_FACTOR: Dict[str, float] = {
    "nano": 1 / 16, "micro": 1 / 8, "small": 1 / 4, "medium": 1 / 2, "large": 1, "xlarge": 2,
}
_DEFAULT_LARGE_HOURLY = 0.10

GP2_PER_GB = 0.10
GP3_PER_GB = 0.08
GP3_PER_IOPS = 0.005  # above 3,000
GP3_PER_MBPS = 0.04  # above 125 MB/s


def ec2_hourly_usd(instance_type: str) -> float:
    family, _, size = (instance_type or "").partition(".")
    base = _LARGE_HOURLY.get(family, _DEFAULT_LARGE_HOURLY)
    if size in _SIZE_FACTOR:
        return base * _SIZE_FACTOR[size]
    if size.endswith("xlarge") and size[:-6].isdigit():
        return base * 2 * int(size[:-6])
    if size == "metal":
        return base * 48
    return base


def ec2_monthly_usd(instance_type: str) -> float:
    return round(ec2_hourly_usd(instance_type) * HOURS_PER_MONTH, 2)


def gp3_target(size_gb: int) -> Tuple[int, int]:
    """gp3 IOPS and throughput that match or beat the gp2 baseline for this size."""
    gp2_iops = min(16000, max(100, 3 * size_gb))
    iops = max(3000, gp2_iops)
    # gp2 delivers up to 250 MB/s on volumes above 170 GiB.
    throughput = 250 if size_gb > 170 else 125
    return iops, throughput


def gp2_to_gp3_monthly_savings(size_gb: int) -> float:
    iops, throughput = gp3_target(size_gb)
    gp2 = size_gb * GP2_PER_GB
    gp3 = size_gb * GP3_PER_GB + (iops - 3000) * GP3_PER_IOPS + (throughput - 125) * GP3_PER_MBPS
    return round(gp2 - gp3, 2)
