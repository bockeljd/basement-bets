"""Daily adaptive policy refresh backed by live archetype learning."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict


class PolicyEngine:
    """Refreshes adaptive learning parameters from graded NCAAM predictions."""

    def refresh_policies(self) -> Dict[str, Any]:
        """Rebuild adaptive learning weights/penalties from graded outcomes."""
        from src.services.archetype_learning_service import rebuild_adaptive_model_learning

        print("[Policy] Starting Daily Refresh...")
        res = rebuild_adaptive_model_learning() or {}
        summary = {
            "status": "ok",
            "total_graded": int(res.get("total_graded") or 0) if isinstance(res, dict) else 0,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        print(f"[Policy] Refresh Complete: {summary}")
        return summary


if __name__ == "__main__":
    engine = PolicyEngine()
    engine.refresh_policies()
