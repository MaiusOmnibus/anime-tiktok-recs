"""The rights gate. Footage is only processed or published with a recorded basis for reuse."""
AUTHORIZED = {
    "owned": "I own this footage",
    "permission": "The rights holder gave me permission",
    "licensed": "Licensed for reuse",
    "cc_by": "Creative Commons BY (credit required)",
    "public_domain": "Public domain",
}


class NotAuthorized(Exception):
    pass


def validate(rights: str, note: str, credit: str = ""):
    if rights == "unverified":
        return
    if rights not in AUTHORIZED:
        raise ValueError(f"unknown rights basis: {rights}")
    if rights != "owned" and not note.strip():
        raise ValueError("add a note saying where the permission or licence comes from")
    if rights == "cc_by" and not credit.strip():
        raise ValueError("CC BY footage needs a credit line")


def require(video: dict):
    if video["rights"] not in AUTHORIZED:
        raise NotAuthorized(f"video {video['id']} has no recorded reuse rights")
    validate(video["rights"], video["rights_note"] or "", video["credit"] or "")
