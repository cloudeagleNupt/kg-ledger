"""Tamper-evident audit log — hash-chained AuditLog (PROV-O-inspired).

Each entry gets a sequence number, the checksum of the previous entry, and its
own checksum computed over all content fields + the link. ``verify_chain``
recomputes the whole chain: any post-hoc edit, deletion, or reordering breaks
it and is reported with the first offending sequence number.

Implemented as a subclass so the vendored base (foundry-ontology-open) stays
untouched; the ActionExecutor appends through the same interface.
"""

import hashlib
import json

from foundry_ontology.engine.audit_log import AuditEntry, AuditLog


class HashChainedAuditLog(AuditLog):
    """AuditLog with a tamper-evident hash chain over entries."""

    def __init__(self) -> None:
        super().__init__()
        # entry_id -> (seq, prev_checksum, checksum)
        self._chain: dict[str, tuple[int, str, str]] = {}
        self._seq = 0
        self._last_checksum = ""

    @staticmethod
    def _checksum(entry: AuditEntry, seq: int, prev_checksum: str) -> str:
        payload = json.dumps({
            "seq": seq,
            "entry_id": entry.entry_id,
            "timestamp": entry.timestamp.isoformat(),
            "action_type_id": entry.action_type_id,
            "executed_by": entry.executed_by,
            "parameters": entry.parameters,
            "effects": entry.effects,
            "success": entry.success,
            "error_message": entry.error_message,
            "prev_checksum": prev_checksum,
        }, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def append(self, entry: AuditEntry) -> str:
        entry_id = super().append(entry)
        stored = self.get(entry_id)
        self._seq += 1
        prev = self._last_checksum
        chk = self._checksum(stored, self._seq, prev)
        self._chain[entry_id] = (self._seq, prev, chk)
        self._last_checksum = chk
        return entry_id

    def chain_of(self, entry_id: str) -> tuple[int, str, str] | None:
        """(seq, prev_checksum, checksum) for an entry, or None."""
        return self._chain.get(entry_id)

    def entries_in_order(self) -> list[AuditEntry]:
        """All entries in chain order (by sequence number)."""
        return sorted(self._entries.values(), key=lambda e: self._chain[e.entry_id][0])

    def verify_chain(self) -> tuple[bool, int]:
        """Recompute and verify the whole chain.

        Returns (ok, n): on success n = number of entries; on failure
        n = sequence number of the first offending entry.
        """
        prev = ""
        for e in self.entries_in_order():
            seq, p, chk = self._chain[e.entry_id]
            if p != prev:
                return False, seq
            if chk != self._checksum(e, seq, p):
                return False, seq
            prev = chk
        return True, len(self._chain)

    def export_chain_json(self, path: str) -> None:
        """Export entries with chain metadata (seq, checksums) as JSON."""
        from pathlib import Path
        records = []
        for e in self.entries_in_order():
            seq, prev, chk = self._chain[e.entry_id]
            records.append({
                "seq": seq,
                "entry_id": e.entry_id,
                "timestamp": e.timestamp.isoformat(),
                "action_type_id": e.action_type_id,
                "executed_by": e.executed_by,
                "parameters": e.parameters,
                "success": e.success,
                "error_message": e.error_message,
                "prev_checksum": prev,
                "checksum": chk,
            })
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
