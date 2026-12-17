"""Shared trust policy for presence, dispatch and offer acceptance."""


import os


def partner_approval_required() -> bool:
    """When on, a partner works only after an admin approved the profile.

    Enable with POMICH_REQUIRE_PARTNER_APPROVAL=1 after existing partners were reviewed
    in the admin panel, otherwise they drop offline on deploy.
    """
    return (os.getenv("POMICH_REQUIRE_PARTNER_APPROVAL") or "").strip().lower() in {"1", "true", "yes", "on"}


def provider_admin_approved(provider: dict) -> bool:
    verification = provider.get("verification") or {}
    return isinstance(verification, dict) and str(verification.get("backgroundCheck") or "").lower() == "passed"


def provider_can_take_orders(provider: dict) -> bool:
    if str(provider.get("accountStatus") or "active").lower() == "disabled":
        return False
    status = str(provider.get("verificationStatus") or "unverified").lower()
    if status == "rejected":
        return False
    if partner_approval_required() and not provider_admin_approved(provider):
        return False
    verification = provider.get("verification") or {}
    return status == "verified" or (isinstance(verification, dict) and verification.get("phone") is True)
