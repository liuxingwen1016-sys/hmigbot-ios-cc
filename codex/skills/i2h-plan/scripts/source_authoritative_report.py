"""Final source-first report accounting; never a target/native acceptance gate."""
from copy import deepcopy
from pathlib import Path
import re
import sys

HANDOFF = "spec/.i2h/source-authoritative-handoff.json"
BLOCK = "source-authoritative-report"


def validate(root, text):
    """Return a current typed source account, or None for the unchanged strict path."""
    root = Path(root).resolve(strict=True)
    present = (root/HANDOFF).exists() or (root/HANDOFF).is_symlink()
    typed = re.search(r"(?m)^ {0,3}(?:`{3,}|~{3,})" + BLOCK + r"(?:\s|$)", text)
    if not present and not typed:
        return None
    scripts = Path(__file__).resolve().parents[2]/"i2h-spec/scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from spec_authoring import _blocks
    from source_authoritative_handoff import validate_inventory

    blocks = list(_blocks(text, {BLOCK}))
    if len(blocks) != 1:
        raise ValueError("source-first final report requires exactly one typed source-authoritative-report block")
    data = blocks[0][3]
    fields = {"schema_version", "source_authoritative_handoff", "source_authoritative_pending",
              "difference_ledger", "difference_report", "difference_ids", "source_runtime_verified"}
    if (not isinstance(data, dict) or set(data) != fields
            or type(data.get("schema_version")) is not int or data["schema_version"] != 1
            or data.get("source_runtime_verified") is not False):
        raise ValueError("source-first final report cannot omit pending/differences or claim source runtime verification")
    # validate_inventory invokes the normal load(), including policy, approval,
    # source/AC/semantics and exact current pending; no report-owned PASS string.
    current = validate_inventory(root, data)
    if current is None:
        raise ValueError("typed source-first report has no current handoff")
    for key in ("difference_ledger", "difference_report"):
        if data[key] != current["authorization"][key]:
            raise ValueError("source-first final report changed current " + key)
    if data["difference_ids"] != current["inputs"]["difference_ids"]:
        raise ValueError("source-first final report lost or altered current difference IDs")
    return deepcopy(data)
