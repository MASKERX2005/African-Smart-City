# Connecting the bins (Arduino Uno R3 and ESP32 versions)

The platform does not care which board a bin uses. It only needs a **signed JSON message** to
`POST /api/v1/ingest`. Your teammates build the circuits; this page is the contract they follow.

## Message
```json
{"bin": "B-014", "fill": [74, 58, 90, 27], "locked": 0, "rssi": -61, "fw": "1.0"}
```
* `fill`: 1 to 4 integers, percent full per compartment, `-1` = sensor fault.
  An Uno bin with one ultrasonic sensor sends `[63]`; an ESP32 bin with four sends four numbers.
* A gateway can send many bins at once: `{"readings": [ {...}, {...} ]}` (max 50).

## Two ways to connect
| Version | Who signs and sends | Notes |
|---|---|---|
| ESP32 bin | the ESP32 itself over Wi-Fi | register it as `bin`. The secret lives on the ESP32 |
| Arduino Uno R3 bin | the Uno cannot do HTTPS or HMAC comfortably, so it sends readings by serial, LoRa or nRF24 to a small **gateway** (an ESP32) which signs and forwards | register the gateway as `gateway`; point each Uno bin's `device_id` to it |

The demo seed already contains both: `ESP-xxx` bins and `GW-NORTH/HARBOR/SOUTH` gateways with Uno bins.

## Signature (headers)
```
X-Device-Id, X-Timestamp (unix seconds), X-Nonce (16-64 hex chars, new each time), X-Signature
X-Signature = HMAC-SHA256(secret_text, "<device>\n<ts>\n<nonce>\nPOST\n/api/v1/ingest\n<sha256_hex(body)>")
```
`secret_text` is the 64-character hex secret **as text** (not decoded to bytes).
The reply carries `X-Response-Signature = HMAC(secret_text, nonce + "\n" + sha256_hex(reply body))`
so the device can check it is talking to the real server. Reference implementation in Python:
`tools/fleet_simulator.py` (about 15 lines, standard library only), easy to port to Arduino C++
with the `mbedtls` functions that ship with the ESP32 core. The ESP32 needs the time (NTP) to
stay inside the 5-minute clock window.

## Register a real device
```
python manage.py add-device ESP-020 bin --hw esp32     # prints the secret once
python manage.py add-device GW-EAST gateway
```
Bins are added in the database (`bins` table: id, place, zone, map position, device_id, comp_names);
the demo seed in `manage.py` shows the pattern.

Not tested here: real hardware. Only the simulator has talked to the server.
