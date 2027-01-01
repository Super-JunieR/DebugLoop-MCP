import re

from debugloop_core import Tool, serve
from debugloop_core.commands import execute


def device_list() -> dict[str, object]:
    """List online HDC target identifiers without choosing a default device."""
    raw = execute("hdc", "list", "targets", timeout=6)
    targets = []
    for line in raw.splitlines():
        text = line.strip()
        if not text or text == "[Empty]":
            continue
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._:-]*", text):
            raise RuntimeError("Unexpected hdc output. Check hdc list targets locally.")
        targets.append(text)
    return {"targets": targets}


def device_inspect(serial: str) -> dict[str, object]:
    """Read OpenHarmony product, model and OS version from one explicitly selected online HDC target."""
    if serial not in device_list()["targets"]:
        raise ValueError("Target is offline or unknown. Refresh device_list.")
    facts = {"serial": serial}
    for field, key in (
        ("product", "const.product.name"),
        ("model", "const.product.model"),
        ("version", "const.ohos.fullname"),
    ):
        value = execute("hdc", "-t", serial, "shell", "param", "get", key, timeout=6)
        if not value or value.lower().startswith(("[fail]", "error:", "get parameter failed")):
            raise RuntimeError(f"Could not read {key} on this target")
        facts[field] = value
    return facts


TOOLS = [Tool(device_list, external=True), Tool(device_inspect, external=True)]


def main() -> None:
    serve("debugloop-device", TOOLS)
