"""Pydantic protocol schemas for encrypted & signed Desktop <-> Android LAN communication."""

from __future__ import annotations
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class PairingRequest(BaseModel):
    device_name: str = Field(..., min_length=1, max_length=80)
    platform: str = Field(default="android")
    pairing_code: str = Field(..., min_length=6, max_length=12)
    capabilities: List[str] = Field(default_factory=list)


class HeartbeatPayload(BaseModel):
    battery_percent: Optional[float] = None
    is_charging: Optional[bool] = None
    network_type: Optional[str] = None
    storage_free_mb: Optional[int] = None
    foreground_package: Optional[str] = None
    accessibility_enabled: bool = False


class CommandResultPayload(BaseModel):
    command_id: str
    success: bool
    output: Any = None
    error: Optional[str] = None


class ShareContentPayload(BaseModel):
    title: str = "Shared from Android"
    content: str
    source_app: Optional[str] = None
    save_to_memory: bool = True
