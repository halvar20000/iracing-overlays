"""
pyirsdk fallback for session-info blocks its YAML parser cannot read.

Hosted sessions (19.12. + 22.12.2026): one value in DriverInfo that YAML
reads as syntax and pyirsdk's ir["DriverInfo"] RAISES - every overlay that
needs the drivers stayed on "waiting for iRacing" (driver card, tower,
trackmap ...), while the quali delta (telemetry only) worked.  iCAS has had
its own reader since 0.1.45; this puts the same tolerant reader under
pyirsdk itself, so every overlay importing it gets the drivers again.

Imported by iracing_sdk_base (all SDKPoller overlays), the dashboard and the
flag overlay.  Only acts when pyirsdk's own parse fails.
"""
import re

_NUM_RE = re.compile(r"^-?\d+(\.\d+)?$")
_HEX_RE = re.compile(r"^0x[0-9a-fA-F]+$")


def _scalar(v: str):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return v[1:-1]
    if _NUM_RE.match(v):
        return float(v) if "." in v else int(v)
    if _HEX_RE.match(v):
        return int(v, 16)
    return v


def parse_block(text: str) -> dict:
    """'Key: value' maps and '- ' list items by indentation, every value taken
    literally (no YAML syntax), numbers as numbers."""
    root: dict = {}
    stack: list = [(-1, root)]
    pending_key = None
    for line in text.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        body = line.strip()
        item = body.startswith("- ") or body == "-"
        if item:
            body = body[2:]
        while len(stack) > 1:
            ind, cont = stack[-1]
            if indent < ind or (isinstance(cont, list) and indent == ind
                                and not item):
                stack.pop()
            else:
                break
        parent = stack[-1][1]
        if pending_key is not None:
            pk, pd, pind = pending_key
            pending_key = None
            if indent > pind or item:
                new = [] if item else {}
                pd[pk] = new
                stack.append((indent, new))
                parent = new
        if item:
            if not isinstance(parent, list):
                continue
            d: dict = {}
            parent.append(d)
            stack.append((indent + 2, d))
            parent = d
        if not isinstance(parent, dict):
            continue
        key, sep, val = body.partition(":")
        if not sep:
            continue
        key, val = key.strip(), val.strip()
        if val == "":
            parent[key] = None
            pending_key = (key, parent, indent)
        else:
            parent[key] = _scalar(val)
    return root


def install(irsdk_mod) -> bool:
    cls = getattr(irsdk_mod, "IRSDK", None)
    orig = getattr(cls, "_parse_yaml", None) if cls else None
    if orig is None or getattr(orig, "_cas_tolerant", False):
        return False
    noted = set()

    def _parse_yaml(self, key, session_data):
        try:
            return orig(self, key, session_data)
        except Exception as exc:
            try:
                raw = self._get_session_info_binary(key)
                if not raw:
                    return None
                tr = getattr(irsdk_mod, "YAML_TRANSLATER", None)
                if tr is not None:
                    raw = raw.translate(tr)
                text = raw.rstrip(b"\x00").decode(
                    getattr(irsdk_mod, "YAML_CODE_PAGE", "cp1252"),
                    errors="replace")
                data = parse_block(text).get(key)
                if data:
                    session_data["data"] = data
                    session_data["update"] = getattr(
                        self, "last_session_info_update", 0)
                if key not in noted:
                    noted.add(key)
                    msg = (str(exc).splitlines() or [""])[0][:160]
                    print(f"[irsdk] {key}: pyirsdk could not parse it ({msg})"
                          f" - own reader used", flush=True)
                return session_data.get("data")
            except Exception:
                return None

    _parse_yaml._cas_tolerant = True
    cls._parse_yaml = _parse_yaml
    return True


try:
    import irsdk as _irsdk
    install(_irsdk)
except Exception:          # no pyirsdk (tests / stubs): nothing to patch
    pass
