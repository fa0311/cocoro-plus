# COCORO AIR & WASH

A Home Assistant custom integration for SHARP air cleaners and washing machines registered with COCORO MEMBERS. AIR and WASH share an account-based integration while using their own cloud APIs. The existing `cocoro_air` domain and installation directory are retained for compatibility.

## Supported features

| Appliance | Entities and controls |
| --- | --- |
| Air cleaner / humidifying air cleaner | Power, exact SHARP operating presets, humidification setting, temperature, humidity, PM2.5, cleaned air volume, odor/dust/cleanliness levels |
| AIR cloud features | Cloud service setting, notification switches and temperature thresholds, electricity rate and daily/monthly cost, outdoor weather and air forecasts, filter/supply life and maintenance dates, refresh button |
| AIR diagnostics | Water tank, actual humidification, empty water tank, plasma setting, child lock, light sensor, maintenance and unit errors, where supported |
| Washing machine | Operation state, remaining minutes, running, reservation and fault indicators, selected course, reservation time, detergent and softener levels (sufficient/low/empty, with the raw value as an attribute) and doses (less/standard/more) while that dispenser is on, registered detergents, and the last wash (when, course and the washer's report); actions to read and download supported courses |

Entities and operating presets depend on the appliance's reported capabilities. Turn the AIR appliance on and wait for its reported running state before selecting a preset; the official API disables preset changes while stopped. Humidification control changes its enabled setting, rather than a target humidity. The separate humidifying indicator reports actual operation. Ordinal levels follow the official application: odor 0–3 and dust/cleanliness 0–4. Suppressed, measuring and out-of-range numeric measurements remain `unknown`; temperature, humidity and PM2.5 expose a `measurement_status` attribute for these cases.

Washer monitoring includes washing, rinsing, spinning, drying, standby, completion, drying-time calculation, reservation and supported cleaning stages. Unknown operation codes and durations remain `unknown`. A physical pause does not reliably change the cloud state: on the tested ES-12X1, it continued reporting drying during a pause. No separate pause indicator or remote start/stop is exposed.

Appliance state is polled every 30 seconds, with one coordinator per appliance. AIR cloud information is read every 15 minutes, or on demand with the refresh button or the `get_cloud_info` action. Commands are followed by a fresh read instead of an optimistic update; cloud delivery can take several seconds. A network or appliance failure makes that appliance unavailable; a failed read of optional AIR cloud information leaves its controls available. An expired session is renewed once; a persistent authentication failure starts Home Assistant's reauthentication.

## Installation and configuration

Add this repository as an **Integration** in [HACS custom repositories](https://www.hacs.dev/docs/faq/custom_repositories/), install it, and restart Home Assistant. Alternatively, copy `custom_components/cocoro_air` into your configuration's `custom_components` directory.

Home Assistant 2026.10 or newer is required.

1. Register appliances in the official [COCORO AIR](https://cocoroplusapp.jp.sharp/air) or [COCORO WASH](https://cocoroplusapp.jp.sharp/wash) application. Complete initial agreements or account verification there.
2. Open **Settings → Devices & services → Add integration → COCORO AIR & WASH**.
3. Enter your COCORO MEMBERS email and password.

One entry stands for one account, and Home Assistant follows it:

- Every air cleaner and washer of the account is added. An appliance you do not want can be disabled on its device page.
- An appliance becomes unavailable only after three failed polls in a row: the cloud fails a few percent of polls of every appliance. A washer keeps its last full state for 10 minutes, since the cloud answers most polls with identification only.
- The account is checked every 15 minutes. An appliance registered later appears by itself, named and placed in an area as the cloud describes it.
- An appliance removed from the account is deleted from Home Assistant once three consecutive checks no longer list it, so that a brief cloud hiccup does not discard its entities. Until then it can also be deleted by hand from its device page.

**Reconfigure** replaces the stored password. Credentials are stored in the config entry. Logs and diagnostics exclude credentials, device identifiers, authentication URLs and raw responses. Diagnostics do include each washer's raw readable properties, so that fields not decoded yet can be worked out.

### Upgrading from 1.x

Entries are migrated on the first start; nothing has to be set up again.

- Entries of the same account are merged into one, and the appliance selection is gone: appliances of the account that were not selected are now added.
- Entity IDs, unique IDs and history are kept. Devices keep the name shown so far as their user-defined name; clear it on the device page to follow the name in the cloud.
- Compatibility aliases from before 1.2 are removed: the water-tank sensor (use the binary sensor), the humidification switch (use the humidifier) and the air-quality sensor (use the cleanliness level).
- Actions require `device_id`; it can no longer be omitted when there is only one appliance.

## Authentication diagnostics

If signing in or reauthentication fails, enable debug logging for `custom_components.cocoro_air`: use **Enable debug logging** on the integration's page, or for a failure during startup add this to `configuration.yaml` and restart:

```yaml
logger:
  logs:
    custom_components.cocoro_air: debug
```

Reproduce the failure once and collect the integration's log lines from the start of the login to the failure. When reporting, include the integration version, the Home Assistant version, and whether it happened at startup, while adding the integration, or during reauthentication.

The log shows each login stage with its method, known endpoint and status, including redirects, and fixed labels for what a login page reports (wrong credentials, CAPTCHA, blocked account, rate limiting). These labels are hints, not definitive reasons. Failed API requests are logged with their route, status and content type. Unknown hosts and paths are redacted; credentials, cookies, query strings, fragments and response bodies are never logged by this integration. Do not enable `httpx`, `httpx2` or `httpcore` logging for a public report: those libraries log full authentication URLs.

A 403 from Sharp's own login endpoint, before any credentials are sent, is reported as a connection problem and retried, not as a rejected password.

## Actions

Actions are available in **Developer tools → Actions** under `cocoro_air`. Each acts on the Home Assistant device selected as `device_id`.

| Action | Purpose |
| --- | --- |
| `get_cloud_info` | Read AIR capabilities, modes, supplies, pets, notifications and hourly tariff |
| `get_history` | Read AIR measurements or daily/monthly electricity-cost history |
| `get_weather` | Read outdoor weather, pollen, PM2.5, yellow-sand and laundry forecasts |
| `set_pet` / `delete_pet` | Manage AIR pet registrations and corresponding presets |
| `set_notifications` | Change supported notification preferences, preserving other fields |
| `set_electricity_tariff` | Set 24 hourly JPY/kWh prices |
| `maintain_supply` | Record cleaning or replacement and reset supported counters |
| `set_prefilter` | Enable or disable disposable-prefilter use |
| `get_wash_course` | Read the selected washer's course details and supported variants |
| `send_wash_course` | Download a supported course into an appliance slot |

Maintenance actions should reflect completed physical maintenance. Capabilities and the official application's restrictions determine which counters can be reset remotely. Read actions return response data for use in scripts and automations.

### Washer course download

Find a course in the official WASH catalogue and copy the `idCode` from its detail link. For example, `0x0003D5C3` identifies the fluffy-towel course on the tested ES-12X1. Course availability and variants are appliance-specific; check `get_wash_course` first.

```yaml
action: cocoro_air.send_wash_course
data:
  device_id: YOUR_HOME_ASSISTANT_DEVICE_ID
  course_id: "0x0003D5C3"
  slot: 1
  drying: false
```

The response contains `accepted`, the course name and slot. This downloads the configuration. To run it, select **Download Course** and press **Start** on the appliance. The slot is checked against the appliance's reported slot count, and unsupported course variants are rejected.

The ES-12X1 can apply a download while returning status 400 with `xdt is invalid`; the official application accepts this response. This integration accepts that specific case only after reading back the requested slot and matching both its internal course code and full catalogue ID. Other errors and mismatched registrations remain failures.

## Verification and implementation

Actual KI-SX70 monitoring, power, humidification, operating presets and AIR cloud reads were checked against the official application. ES-12X1 discovery, spinning/drying/washing state, remaining time, standby, course delivery and registered-course readback were checked with the real appliance. Numeric/ordinal boundaries and measurement flags were also checked against the official JavaScript and its UI using mock responses.

Both services use `https://cocoroplusapp.jp.sharp`, with separate `/v1/cocoro-air/` and `/v1/cocoro-wash/` endpoints and OAuth callbacks, hence one session each. Embedded response statuses are checked even when the HTTP status is 200. `protocol.py`, `cloud.py` and the parsers in `air.py` and `wash.py` decode AIR's `k1/k2/k3` and WASH's ECHONET properties without depending on Home Assistant.

Other compatible air cleaners and washers may work; unrelated appliance classes are excluded from discovery. The integration uses the official web application's undocumented cloud APIs, so vendor changes may require updates.

## Development

```sh
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

The tests run the integration inside Home Assistant against a fake cloud (`tests/conftest.py`); they cover the config flow, discovery of added and removed appliances, the migration from 1.x, entity controls, actions and diagnostics.

This project continues the work of [yuyuvn](https://github.com/yuyuvn/cocoro-air) and [hldh214](https://github.com/hldh214/cocoro-air).
