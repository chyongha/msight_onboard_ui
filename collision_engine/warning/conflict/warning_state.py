import uuid
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple


@dataclass
class WarningSnapshot:
    active: bool
    active_keys: Set[Tuple[int, int]]
    new_keys: Set[Tuple[int, int]]
    risky_vru_ids: List[int]
    message: str
    active_conflicts: List              # List[ConflictPair] — untyped to avoid circular import
    event_ids: Dict[Tuple[int, int], str]  # (veh_id, vru_id) -> UUID for the conflict event


class WarningSignalController:
    """
    Per-pair passthrough: active_keys and active_conflicts reflect exactly what the
    engine reports each step. A fresh UUID is assigned when a pair first appears and
    released when it disappears.
    """

    def __init__(
        self,
        message_style: str = "generic",
        message_builder: Optional[Callable[[bool, List[int]], str]] = None,
    ):
        self._active_keys: Set[Tuple[int, int]] = set()
        self._risky_vru_ids: List[int] = []
        self._message_style = message_style
        self._message_builder = message_builder
        self._pair_event_id: dict = {}     # (veh_id, vru_id) -> UUID string for the event

    @property
    def active(self) -> bool:
        return bool(self._active_keys)

    def update(
        self,
        current_conflicts,                          # Iterable[ConflictPair]
        risky_vru_ids: Optional[Iterable[int]] = None,
    ) -> WarningSnapshot:
        current_conflicts = list(current_conflicts)
        current_keys = {(w.vehicle_id, w.vru_id) for w in current_conflicts}

        prev_active = set(self._active_keys)
        new_keys = current_keys - prev_active

        for key in prev_active - current_keys:
            self._pair_event_id.pop(key, None)
        for key in new_keys:
            self._pair_event_id[key] = str(uuid.uuid4())

        self._active_keys = current_keys

        if risky_vru_ids is not None:
            self._risky_vru_ids = sorted(set(int(v) for v in risky_vru_ids))
        else:
            self._risky_vru_ids = sorted({vru_id for _, vru_id in self._active_keys})

        active = bool(self._active_keys)
        message = self._format_message(active, self._risky_vru_ids)

        return WarningSnapshot(
            active=active,
            active_keys=set(self._active_keys),
            new_keys=new_keys,
            risky_vru_ids=list(self._risky_vru_ids),
            message=message,
            active_conflicts=current_conflicts,
            event_ids=dict(self._pair_event_id),
        )

    def _format_message(self, active: bool, risky_vru_ids: List[int]) -> str:
        if self._message_builder is not None:
            return self._message_builder(active, list(risky_vru_ids))

        if self._message_style == "onboard":
            return "Warning for VRU" if active else "No warning"

        if self._message_style == "mobile":
            if active and risky_vru_ids:
                return f"Mobile warning: risky VRU IDs {risky_vru_ids}"
            return "Mobile warning active" if active else "No mobile warning"

        if active and risky_vru_ids:
            return f"Warning for VRU: {risky_vru_ids}"
        return "Warning for VRU" if active else "No warning"
