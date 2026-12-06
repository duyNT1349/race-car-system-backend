# Backend: ESP32 --(Serial/USB)--> this program --(WebSocket)--> the web page
# Start it with:  python main.py
import asyncio
import json
import random
from contextlib import asynccontextmanager
from typing import Optional

import serial
import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

# [ADDED - DB START]
from database import add_lap, get_laps, init_db
# [ADDED - DB END]
from serial_parser import parse_line, parse_websocket_packet

SERIAL_PORT = "COM3"
BAUD_RATE = 115200  # must match Serial.begin(115200) in the ESP32 code
SIMULATE_FOUL_CAR = 0  # simulation mode only: set to 0 for a normal finish

# [ADDED - DB START]
CAR_NAMES: dict[int, str] = {
    1: "Car 1",
    2: "Car 2",
}
# [ADDED - DB END]

# 1. Connect to the ESP32. If it is not plugged in, we run in SIMULATION mode.
try:
    ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=0.2)
    print(f"Successfully connected to hardware via {SERIAL_PORT}!")
except Exception as e:
    ser = None
    print(f"Hardware not connected ({e}). Running in SIMULATION mode.")

# 2. The browsers currently connected to the dashboard
connected_clients: list[WebSocket] = []
sim_task: Optional[asyncio.Task] = None  # the running fake lap (simulation mode only)


# [ADDED - DB START]
def resolve_car_name(car_id: object) -> str:
    """Resolve a numeric car ID into a readable display name."""
    if isinstance(car_id, int) and not isinstance(car_id, bool):
        return CAR_NAMES.get(car_id, f"Car {car_id}")
    return "Car 1"
# [ADDED - DB END]


async def broadcast(payload: dict) -> None:
    """Send one message to every connected browser."""
    message = json.dumps(payload)
    for client in list(connected_clients):
        try:
            await client.send_text(message)
        except Exception:
            if client in connected_clients:
                connected_clients.remove(client)


# [ADDED - DB START]
async def publish_event(event: Optional[dict], raw_text: Optional[str] = None) -> None:
    """Save lap results to the database, broadcast events, and push up to 10 laps to UI."""
    if not isinstance(event, dict):
        return

    payload = dict(event)
    if raw_text is not None:
        payload["text"] = raw_text  # keep the original text too, handy for debugging

    if payload.get("type") == "result":
        lap_time = payload.get("lap_time_s")
        if not isinstance(lap_time, (int, float)) or isinstance(lap_time, bool):
            return

        speed = payload.get("speed_kmh")
        clean_speed = (
            float(speed)
            if isinstance(speed, (int, float)) and not isinstance(speed, bool)
            else None
        )

        # Persist lap to SQLite (keeps latest 10 laps) and refresh laps_history.txt.
        laps_10 = add_lap(
            car_name=resolve_car_name(payload.get("car_id")),
            lap_time_s=float(lap_time),
            speed_kmh=clean_speed,
        )

        await broadcast(payload)
        await broadcast({
            "type": "laps_update",
            "laps": laps_10,
        })
        return

    await broadcast(payload)
# [ADDED - DB END]


async def handle_line(raw: str) -> None:
    """One line from the ESP32 -> a clean message for the browsers."""
    print(f"[EVENT] {raw}")
    event = parse_line(raw)
    if event:
        # [ADDED - DB START]
        if event.get("type") == "result":
            print(f"[SAVING RESULT] {event}")
        await publish_event(event, raw_text=raw)
        # [ADDED - DB END]


async def read_serial_forever() -> None:
    """ONE background job that reads the ESP32, no matter how many browsers are open."""
    while True:
        if ser and ser.is_open:
            data = await asyncio.to_thread(ser.readline)  # waits up to 0.2 s
            line = data.decode("utf-8", errors="ignore").strip()
            if line:
                print(f"[ESP32 -> Backend] {line}")
                await handle_line(line)
        else:
            await asyncio.sleep(0.5)


async def simulate_lap() -> None:
    """SIMULATION mode: pretend to be the ESP32 and 'print' the same lines."""
    for line, wait in (("DEN DO", 2), ("DEN VANG", 2), ("DEN XANH - XUAT PHAT!", 3)):
        await handle_line(line)
        if line == "DEN VANG" and SIMULATE_FOUL_CAR:
            await handle_line(f"FOUL,{SIMULATE_FOUL_CAR}")
        await asyncio.sleep(wait)
    for car_id in (1,):
        if car_id != SIMULATE_FOUL_CAR:
            lap = random.uniform(11, 14)
            speed = random.uniform(3, 8)
            await handle_line(f"RESULT,{car_id},{lap:.2f},{speed:.1f}")


async def handle_command(cmd: str) -> None:
    """A button was pressed on the web page."""
    global sim_task
    if cmd == "start":
        await broadcast({"type": "status", "state": "waiting"})
        if ser and ser.is_open:
            ser.write(b"START\n")
            print("[Backend -> ESP32] Sent START")
        else:
            sim_task = asyncio.create_task(simulate_lap())
    elif cmd == "reset":
        await broadcast({"type": "status", "state": "idle"})
        if ser and ser.is_open:
            ser.write(b"RESET\n")
            print("[Backend -> ESP32] Sent RESET")
        elif sim_task:
            sim_task.cancel()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize database tables and start the background serial reader task."""
    # [ADDED - DB START]
    init_db()
    # [ADDED - DB END]
    task = asyncio.create_task(read_serial_forever())  # starts with the server
    yield
    task.cancel()
    if ser and ser.is_open:
        ser.close()


app = FastAPI(lifespan=lifespan)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    """Handle WebSocket connections, commands, and telemetry packets."""
    await websocket.accept()
    connected_clients.append(websocket)
    print("A WebSocket client has connected.")

    # [ADDED - DB START]
    # Send existing up-to-10 laps right away so newly opened dashboards show current data.
    await websocket.send_text(json.dumps({
        "type": "laps_update",
        "laps": get_laps(),
    }))
    # [ADDED - DB END]

    try:
        while True:
            data = await websocket.receive_text()  # waits for a command from the page
            try:
                packet = json.loads(data)
            except json.JSONDecodeError:
                print(f"Invalid JSON from web: {data}")
                continue
            if not isinstance(packet, dict):
                print(f"Ignoring non-object WebSocket message: {data}")
                continue

            if "command" in packet:
                await handle_command(str(packet["command"]).strip().lower())
                continue

            # Telemetry clients send data to the backend; they are not dashboard clients.
            if websocket in connected_clients:
                connected_clients.remove(websocket)
            events = parse_websocket_packet(packet)
            if not events:
                print(f"Ignoring unrecognized WebSocket message: {data}")
                continue
            for event in events:
                # [ADDED - DB START]
                await publish_event(event)
                # [ADDED - DB END]
    except WebSocketDisconnect:
        pass
    finally:
        if websocket in connected_clients:
            connected_clients.remove(websocket)
        print("User disconnected.")


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000, reload=False)