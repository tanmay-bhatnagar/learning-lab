"""Load persisted workspace settings."""

from __future__ import annotations

from pydantic import ValidationError

from lab.contracts import StoreProtocol
from lab.errors import CorruptData
from lab.storage import read_json
from lab.web.schemas import Settings


def load_settings(store: StoreProtocol) -> Settings:
    try:
        return Settings.model_validate(read_json(store.settings, {}))
    except ValidationError:
        raise CorruptData(f"Invalid saved data in {store.settings.name}; restore a backup before retrying.") from None
