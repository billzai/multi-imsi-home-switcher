"""Carrier registry, verification metadata, and physical card identity matching."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CarrierSpec:
    mcc: str
    mnc: str
    name: str
    country: str
    verified: bool
    known_roaming_plmns: tuple[str, ...] = ()
    iccid_prefixes: tuple[str, ...] = ()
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
        known_roaming_plmns=("20404",),
        iccid_prefixes=("896366",),
        notes="Hardware-verified on DITO Multi-IMSI eSIM (204-04 -> 515-66 via USAT/STK under compat profile).",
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


def match_card_identity(
    carrier: CarrierSpec,
    initial_imsi: str | None,
    iccid: str | None,
) -> tuple[bool, str]:
    """Verify whether the inserted card matches the known verified carrier identity."""
    if not carrier.verified:
        return False, "target_carrier_unverified"
    if carrier.iccid_prefixes:
        if iccid is None:
            return False, "iccid_unavailable_cannot_confirm_card"
        if not any(iccid.startswith(prefix) for prefix in carrier.iccid_prefixes):
            return False, "iccid_prefix_mismatch"
    if initial_imsi is None:
        return False, "imsi_unavailable"
    allowed_plmns = (carrier.plmn,) + carrier.known_roaming_plmns
    if not any(initial_imsi.startswith(p) for p in allowed_plmns):
        return False, "imsi_plmn_mismatch"
    return True, "verified_card_match"
