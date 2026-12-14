"""ApiUploadUsage - files received by one management API key, for its limits.

One record per request that sent files. The per-key hourly limits on upload
volume (services/mgmt_uploads.py) sum these over the window; records expire a
day after they are written, well past the longest window.
"""

import datetime

import pymongo
from beanie import Document
from pydantic import Field


class ApiUploadUsage(Document):
    api_key_id: str
    files: int
    bytes: int
    created_at: datetime.datetime = Field(
        default_factory=lambda: datetime.datetime.now(tz=datetime.timezone.utc)
    )

    class Settings:
        name = "api_upload_usage"
        indexes = [
            [("api_key_id", 1), ("created_at", 1)],
            pymongo.IndexModel([("created_at", 1)], expireAfterSeconds=86400),
        ]
