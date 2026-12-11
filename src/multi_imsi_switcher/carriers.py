"""Carrier registry and verification metadata."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CarrierSpec:
    mcc: str
    mnc: str
    name: str
    country: str
    verified: bool
    notes: str = ""

    @property
    def plmn(self) -> str:
        return f"{self.mcc}{self.mnc}"

    @property
    def plmn_dashed(self) -> str:
        return f"{self.mcc}-{self.mnc}"


CARRIER_REGISTRY: dict[tuple[str, str], CarrierSpec] = {
    ("515", "66"): CarrierSpec(
        mcc="515",
        mnc="66",
        name="DITO Philippines",
        country="PH",
        verified=True,
        notes="Verified on DITO Multi-IMSI eSIM (204-04 -> 515-66 via USAT/STK).",
    ),
}


def lookup_carrier(mcc: str, mnc: str) -> CarrierSpec:
    """Return CarrierSpec for (mcc, mnc), marking unknown carriers as unverified."""
    key = (mcc, mnc)
    if key in CARRIER_REGISTRY:
        return CARRIER_REGISTRY[key]
    return CarrierSpec(
        mcc=mcc,
        mnc=mnc,
        name=f"Unverified Carrier ({mcc}-{mnc})",
        country="UNKNOWN",
        verified=False,
        notes="Not verified on hardware. Read-only --inspect / --dry-run allowed; switch requires --allow-unverified.",
    )
