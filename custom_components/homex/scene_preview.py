"""Live preview of a dynamic scene while it is edited.

The scene dialog opens a preview session on a room
(``homex/scene/preview/start``, a websocket subscription): the state of the
room's lights is snapshotted, and any running animation of the room stops.
Each change in the dialog sends the lights' settings
(``homex/scene/preview/set``): the chosen lights take their colour /
brightness / white temperature right away (only what changed is sent), the
room's other lights go off for fades (as their scene does).

Closing the dialog (saved or not) unsubscribes: the lights get back the
state they had before the preview. Closing the browser tab (websocket gone)
restores them too. Two dialogs previewing the same room share one session:
the lights are restored when the last one closes.
"""

from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import Context, HomeAssistant, State, callback
from homeassistant.helpers.state import async_reproduce_state

from .const import DOMAIN, HUB_DATA

_LOGGER = logging.getLogger(__name__)

PREVIEWS = "_scene_previews"
TRANSITION_S = 0.4


class PreviewSession:
    """One room's preview: the lights' state before it, what was sent since."""

    def __init__(self, hass: HomeAssistant, room_id: str, lights: list[str]) -> None:
        self.hass = hass
        self.room_id = room_id
        self.lights = lights
        self.snapshot: list[State] = [
            st for e in lights if (st := hass.states.get(e)) is not None
            and st.state not in ("unavailable", "unknown")
        ]
        self.sent: dict[str, tuple] = {}
        self.users = 0

    def _context(self) -> Context:
        controller = _controller(self.hass, self.room_id)
        return controller.new_context() if controller is not None else Context()

    async def async_apply(self, lights: list[dict], others_off: bool) -> None:
        chosen = {}
        for light in lights:
            entity_id = light.get("entity_id")
            if entity_id not in self.lights:
                continue
            pct = max(1, min(100, int(light.get("brightness") or 100)))
            data: dict = {"brightness": round(pct * 255 / 100)}
            if light.get("kelvin"):
                data["color_temp_kelvin"] = int(light["kelvin"])
            elif light.get("color"):
                data["rgb_color"] = [int(c) for c in light["color"][:3]]
            chosen[entity_id] = data
        context = self._context()
        for entity_id, data in chosen.items():
            key = ("on", tuple(sorted((k, str(v)) for k, v in data.items())))
            if self.sent.get(entity_id) == key:
                continue
            self.sent[entity_id] = key
            await self._call("turn_on", {"entity_id": entity_id, **data}, context)
        if others_off:
            off = [
                e for e in self.lights
                if e not in chosen and self.sent.get(e) != ("off",)
            ]
            for entity_id in off:
                self.sent[entity_id] = ("off",)
            if off:
                await self._call("turn_off", {"entity_id": off}, context)

    async def _call(self, service: str, data: dict, context: Context) -> None:
        try:
            await self.hass.services.async_call(
                "light", service, {**data, "transition": TRANSITION_S},
                blocking=False, context=context,
            )
        except Exception as err:  # noqa: BLE001 - one light must not stop the preview
            _LOGGER.warning("Homex scene preview: [%s] %s failed: %s", self.room_id, service, err)

    async def async_restore(self) -> None:
        if not self.sent:
            return  # nothing changed
        touched = [st for st in self.snapshot if st.entity_id in self.sent]
        _LOGGER.debug("Homex scene preview: [%s] restoring %d light(s)", self.room_id, len(touched))
        try:
            await async_reproduce_state(self.hass, touched, context=self._context())
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Homex scene preview: [%s] restore failed", self.room_id)


def _controller(hass: HomeAssistant, room_id: str):
    hub = hass.data.get(DOMAIN, {}).get(HUB_DATA)
    return hub.controllers.get(room_id) if hub else None


def _sessions(hass: HomeAssistant) -> dict[str, PreviewSession]:
    return hass.data.setdefault(DOMAIN, {}).setdefault(PREVIEWS, {})


@websocket_api.websocket_command(
    {vol.Required("type"): "homex/scene/preview/start", vol.Required("room_id"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_scene_preview_start(hass: HomeAssistant, connection, msg) -> None:
    """Open a preview on a room (a subscription: unsubscribing restores)."""
    room_id = msg["room_id"]
    controller = _controller(hass, room_id)
    if controller is None:
        connection.send_error(msg["id"], "not_found", "unknown room")
        return
    sessions = _sessions(hass)
    session = sessions.get(room_id)
    if session is None:
        controller.cancel_animation()
        lights = [
            e for e in controller.devices
            if e.startswith("light.") and not e.startswith("light.homex_")
        ]
        session = sessions[room_id] = PreviewSession(hass, room_id, lights)
    session.users += 1

    @callback
    def _end() -> None:
        session.users -= 1
        if session.users > 0:
            return
        if sessions.get(room_id) is session:
            sessions.pop(room_id)
        hass.async_create_task(session.async_restore())

    connection.subscriptions[msg["id"]] = _end
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homex/scene/preview/set",
        vol.Required("room_id"): str,
        vol.Required("lights"): list,
        vol.Optional("others_off", default=True): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_scene_preview_set(hass: HomeAssistant, connection, msg) -> None:
    """Show the dialog's light settings on the room's lights."""
    session = _sessions(hass).get(msg["room_id"])
    if session is None:
        connection.send_error(msg["id"], "no_preview", "no preview running for this room")
        return
    await session.async_apply(
        [light for light in msg["lights"] if isinstance(light, dict)], msg["others_off"]
    )
    connection.send_result(msg["id"])


WS_COMMANDS = (ws_scene_preview_start, ws_scene_preview_set)
