"""Constants for the COCORO AIR & WASH integration."""

from datetime import timedelta
from enum import StrEnum

DOMAIN = "cocoro_air"
MANUFACTURER = "Sharp"

BASE_URL = "https://cocoroplusapp.jp.sharp"
AUTH_HOST = "auth.cocoromembers.jp.sharp"
REQUEST_TIMEOUT = 30
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

STATE_INTERVAL = timedelta(seconds=30)
CLOUD_INTERVAL = timedelta(minutes=15)
DISCOVERY_INTERVAL = timedelta(minutes=15)
# The cloud occasionally answers with partial data, and removing an appliance
# discards its entity customisations, so one incomplete listing is not enough.
STALE_AFTER_DISCOVERIES = 3


class Service(StrEnum):
    """COCORO services, each with its own login and API namespace."""

    AIR = "air"
    WASH = "wash"


OBJECT_IDS = {Service.AIR: "0x013501", Service.WASH: "0x03d301"}
