"""L1(스프링) 릴레이 규격의 봉투. 기준은 Bori_1Layer_Server 의 docs/protocol/l1-l2-websocket.md 다."""

import json
import uuid
from datetime import datetime, timezone
from typing import Any


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def envelope(message_type: str, data: dict[str, Any], reply_to: str | None = None) -> str:
    return json.dumps(
        {
            "type": message_type,
            "id": str(uuid.uuid4()),
            "replyTo": reply_to,
            "ts": now_iso(),
            "data": data,
        },
        ensure_ascii=False,
    )
