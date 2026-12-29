"""Tesla's answers as they came, for finding out why something looks off. Keys, tokens and anything about a person are taken out before saving."""
import json
import re

import codes as C
from report import FIELDS

SECRET = re.compile(r"token|secret|passw|authori[sz]|credential|api_?key|client_?id|cookie|session|assertion", re.I)
PERSON = {"owner", "owners", "customer", "user", "username", "person", "buyer", "seller", "email", "phone", "mobile", "address", "zip", "zipcode", "postal", "contact", "birth", "birthday",
          "license", "licence", "plate", "registration", "latitude", "longitude", "lat", "lon", "lng", "account", "nickname"}
PLACE = {"city", "street", "location", "name"}      # only as a whole name, so a field like cityStreets still shows
NAMED = re.compile(r"(first|last|full|middle|given|family|driver|display|vehicle)[_ ]?(name|id)", re.I)
TOP = 60_000        # characters kept of one answer
ITEM = {"code", "name", "price"}


def words(key):
    return {w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", str(key))}


def clean(body, secrets=(), item=False):
    """The same answer without the key, secret or token used, anything that looks like one, or anything that may be about a person."""
    if isinstance(body, dict):
        out = {}
        for k, v in list(body.items())[:500]:
            k = str(k)[:100]
            if k not in FIELDS and SECRET.search(k):
                v = "[removed: may be a key]"
            elif k not in FIELDS and (words(k) & PERSON or NAMED.search(k) and not (k == "displayName" and "code" in body) or k.lower() in PLACE and not item and "code" not in body):
                v = "[removed: may be about a person]"
            else:
                v = clean(v, secrets, k == "equipmentPrice")
            out[k] = v
        return out
    if isinstance(body, list):
        return [clean(v, secrets, item) for v in body[:2000]]
    if isinstance(body, str):
        for s in filter(None, secrets):
            body = body.replace(s, "[removed]")
        body = re.sub(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=\-]{8,}", r"\1 [removed]", body)
        body = re.sub(r"\beyJ[A-Za-z0-9_\-.]{10,}|\b[A-Za-z0-9_\-]{40,}\b", "[removed]", body)
        return re.sub(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+", "[removed]", body)[:TOP]
    return body


def pack(body):
    text = json.dumps(body, ensure_ascii=False)
    return text if len(text) <= TOP * 2 else json.dumps(text[:TOP] + " [cut here]", ensure_ascii=False)


def unknown(body):
    """What this site has no meaning for: option codes, and fields Tesla's documentation doesn't list."""
    rec = body.get("response", body) if isinstance(body, dict) else None
    if not isinstance(rec, dict):
        return {"codes": [], "fields": []}
    its = [i for i in rec.get("equipmentPrice") or [] if isinstance(i, dict)] if isinstance(rec.get("equipmentPrice"), list) else []
    codes = {}
    for i in its:
        c = C.norm(i.get("code"))
        if c and (C.group(c) == C.OTHER or c not in C.NAMES and not str(i.get("name") or "").strip()):
            codes[c] = str(i.get("name") or "").strip()[:120]
    fields = [k for k in rec if k not in FIELDS] + sorted({f"equipmentPrice: {k}" for i in its for k in i if k not in ITEM})
    return {"codes": [{"code": c, "name": n or None} for c, n in codes.items()], "fields": fields}
