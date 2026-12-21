"""Heating systems: the boilers / heat pumps behind the heating zones.

A system serves the global heating or some zones. A boiler drives a dry
contact (a switch entity): on as soon as its scope needs heat (the
binary_sensor.homex_heating_needed[_<zone>] logic), off otherwise and while
heating is disabled globally. With its
"agressive mode" enabled, the tolerance mode of its scope (global: every
zone; else its zones) switches to agressive while the contact is on, and back
to normal when it turns off.

A buffer tank drives a circulator (a switch entity) from temperature
sensors (setpoint, tank, flow, return) and circulation rules. Each rule
compares a gap between two temperatures with its delta and tolerance:
- "setpoint_tank": gap = setpoint - tank;
- "flow_return": gap = flow - return;
both floored at 0 (a negative gap means nothing to catch up).
It asks for circulation once gap >= delta and stops asking once
gap < tolerance (hysteresis in between). The circulator runs while any rule
asks for it AND the heating demands heat (the system's scope needs heat,
heating enabled globally). Its "respond to heating demands" option (on by
default, "on_demand") starts it too as soon as a new heating demand appears:
a radiator valve of its scope starts heating (hvac_action turns "heating").
That start holds for the minimal runtime (at least KICK_MIN_S), then the
rules decide again. Its manual force, a Homex switch
(switch.homex_system_<id>_force, persisted in the store as "forced"), runs
it whatever the rules and the demand, while heating is enabled globally. Once started it runs at least min_runtime minutes,
whatever stops it.

A buffer tank has a scope (global or zones: whose heat demand counts) and an
agressive mode too: the tolerance of its scope is agressive while the
circulator runs.

Every boiler and buffer tank exposes entities (binary_sensor / sensor /
switch homex_system_<id>_<key>): its demand, its drive decision, its rules
and gaps, the minimal runtime left, and a switch for its agressive mode.

Heat pumps (legacy) have no behaviour. Systems live in the heating Store
document (see heating.py) under "systems".
"""

from __future__ import annotations

import logging
import time

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from datetime import timedelta

from .const import DOMAIN
from .heating import STORE_DATA, _clean_id, _doc, _save, tolerance_mode
from .heating_zones import zones_manager
from .i18n import tr

_LOGGER = logging.getLogger(__name__)

# User-facing strings (see i18n.py).
_STRINGS = {
    "en": {
        "entity_demand": "Demand",
        "entity_contact": "Dry contact",
        "entity_circulation": "Circulation",
        "entity_rule_setpoint_tank": "Rule setpoint / tank",
        "entity_rule_flow_return": "Rule flow / return",
        "entity_gap_setpoint_tank": "Delta setpoint - tank",
        "entity_gap_flow_return": "Delta flow - return",
        "entity_min_runtime_left": "Minimum runtime left",
        "entity_runtime_today": "Runtime today",
        "entity_force": "Manual override",
        "sensor_setpoint": "setpoint",
        "sensor_tank": "tank",
        "sensor_flow": "flow",
        "sensor_return": "return",
        "name_id_type_required": "Name, id and type required",
        "contact_domain": "The dry contact must be a switch or an input_boolean",
        "invalid_sensor": "Invalid sensor: {entity}",
        "circulator_domain": "The circulator must be a switch or an input_boolean",
        "invalid_min_runtime": "Invalid minimum runtime",
        "unknown_rule_type": "Unknown rule type",
        "rule_once": "Each rule type can only be added once",
        "rule_sensors_required": "Sensor required by the rule: {sensors}",
        "delta_tolerance_required": "Delta and tolerance required",
        "delta_gt_tolerance": "Delta must be > tolerance ≥ 0",
        "system_exists": "A system with the id “{id}” already exists.",
        "system_not_found": "System not found",
    },
    "fr": {
        "entity_demand": "Demande",
        "entity_contact": "Contact sec",
        "entity_circulation": "Circulation",
        "entity_rule_setpoint_tank": "Règle consigne / ballon",
        "entity_rule_flow_return": "Règle départ / retour",
        "entity_gap_setpoint_tank": "Delta consigne - ballon",
        "entity_gap_flow_return": "Delta départ - retour",
        "entity_min_runtime_left": "Temps minimal restant",
        "entity_runtime_today": "Durée d'activité aujourd'hui",
        "entity_force": "Forçage manuel",
        "sensor_setpoint": "consigne",
        "sensor_tank": "ballon",
        "sensor_flow": "départ",
        "sensor_return": "retour",
        "name_id_type_required": "Nom, id et type requis",
        "contact_domain": "Le contact sec doit être un switch ou un input_boolean",
        "invalid_sensor": "Capteur invalide : {entity}",
        "circulator_domain": "Le circulateur doit être un switch ou un input_boolean",
        "invalid_min_runtime": "Temps d'exécution minimal invalide",
        "unknown_rule_type": "Type de règle inconnu",
        "rule_once": "Chaque type de règle ne peut être ajouté qu'une fois",
        "rule_sensors_required": "Capteur requis par la règle : {sensors}",
        "delta_tolerance_required": "Delta et tolérance requis",
        "delta_gt_tolerance": "Il faut delta > tolérance ≥ 0",
        "system_exists": "Un système avec l'id « {id} » existe déjà.",
        "system_not_found": "Système introuvable",
    },
}

HEATING_SYSTEMS = "_heating_systems"
SYSTEM_TYPES = ("boiler", "heat_pump", "buffer_tank")
CONTACT_DOMAINS = ("switch", "input_boolean")
SETPOINT_DOMAINS = ("sensor", "input_number", "number")
TANK_SENSORS = ("setpoint_sensor", "tank_sensor", "flow_sensor", "return_sensor")
# Rule type -> (minuend, subtrahend) sensors of its gap.
RULE_GAPS = {
    "setpoint_tank": ("setpoint_sensor", "tank_sensor"),
    "flow_return": ("flow_sensor", "return_sensor"),
}
LEGACY_RULES = {"delta": "setpoint_tank"}
GLOBAL = "global"
NEEDED_PREFIX = "binary_sensor.homex_heating_needed"
DRIVEN_TYPES = ("boiler", "buffer_tank")
ENTITY_PREFIX = "homex_system_"
# A start on a new heating demand runs at least this long (seconds), even
# with no minimal runtime.
KICK_MIN_S = 60
def system_entity_keys(
    hass: HomeAssistant, system: dict
) -> dict[str, list[tuple[str, str]]]:
    """Per platform, the (key, label) of the entities a system exposes."""
    stype = system.get("type")
    if stype not in DRIVEN_TYPES:
        return {}

    def entry(key: str) -> tuple[str, str]:
        return key, tr(hass, _STRINGS, f"entity_{key}")

    binary = [entry("demand")]
    sensors: list[tuple[str, str]] = []
    if stype == "boiler":
        binary.append(entry("contact"))
    else:
        binary.append(entry("circulation"))
        for rule in system.get("rules") or []:
            rtype = LEGACY_RULES.get(rule.get("type"), rule.get("type"))
            if rtype in RULE_GAPS:
                binary.append(entry(f"rule_{rtype}"))
                sensors.append(entry(f"gap_{rtype}"))
        sensors.append(entry("min_runtime_left"))
        sensors.append(entry("runtime_today"))
    return {
        "binary_sensor": binary,
        "sensor": sensors,
        "switch": [entry("force")] if stype == "buffer_tank" else [],
    }


def systems_manager(hass: HomeAssistant) -> "HeatingSystems":
    data = hass.data.setdefault(DOMAIN, {})
    manager = data.get(HEATING_SYSTEMS)
    if manager is None:
        manager = data[HEATING_SYSTEMS] = HeatingSystems(hass)
    return manager


class HeatingSystems:
    """Drives each boiler's dry contact from its scope's heating demand."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._unsub = None
        # Buffer tanks: per system, each rule's hysteresis state, when the
        # circulator was started by us, and the pending min-runtime re-check.
        self._rules_on: dict[str, list[bool]] = {}
        self._started: dict[str, float] = {}
        self._timers: dict[str, object] = {}
        # Buffer tanks with a new heating demand to answer (consumed by the
        # next drive pass), and the hold (s) of a run started by one.
        self._kicks: set[str] = set()
        self._hold: dict[str, float] = {}
        # Last computed status per system (read by the entities).
        self.status: dict[str, dict] = {}
        # Exposed entities: per platform, its add callback and its entities
        # by (system id, key).
        self._add: dict[str, AddEntitiesCallback] = {}
        self._entities: dict[str, dict[tuple[str, str], object]] = {}
        self._tick_unsub = None

    def _systems(self) -> list[dict]:
        return (self.hass.data.get(DOMAIN, {}).get(STORE_DATA) or {}).get("systems", [])

    @callback
    def start(self) -> None:
        # Demand changes surface as heating_needed binary sensor changes; a
        # dry contact switched by hand is put back in line too.
        self._unsub = self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._on_state)

    @callback
    def stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None
        for cancel in self._timers.values():
            cancel()
        self._timers.clear()
        self._kicks.clear()
        if self._tick_unsub:
            self._tick_unsub()
            self._tick_unsub = None

    # -- Exposed entities ----------------------------------------------------

    def system(self, sid: str) -> dict | None:
        return next((s for s in self._systems() if s.get("id") == sid), None)

    async def async_setup_platform(
        self, domain: str, add_entities: AddEntitiesCallback
    ) -> None:
        """A platform (binary_sensor / sensor / switch) is ready: drop the
        registry entries of removed systems, add the current ones."""
        await _doc(self.hass)
        self._add[domain] = add_entities
        self._entities[domain] = {}
        wanted = {
            f"{ENTITY_PREFIX}{s['id']}_{key}"
            for s in self._systems()
            for key, _ in system_entity_keys(self.hass, s).get(domain, [])
        }
        ent_reg = er.async_get(self.hass)
        for reg in list(ent_reg.entities.values()):
            if (
                reg.platform == DOMAIN
                and reg.domain == domain
                and reg.unique_id.startswith(ENTITY_PREFIX)
                and reg.unique_id not in wanted
            ):
                ent_reg.async_remove(reg.entity_id)
        self.sync_entities()
        if self._tick_unsub is None:
            # The minimal runtime left counts down between state changes.
            self._tick_unsub = async_track_time_interval(
                self.hass, self._tick, timedelta(seconds=10)
            )

    @callback
    def unload_platform(self, domain: str) -> None:
        self._add.pop(domain, None)
        self._entities.pop(domain, None)
        if not self._add and self._tick_unsub:
            self._tick_unsub()
            self._tick_unsub = None

    @callback
    def sync_entities(self) -> None:
        """Add the entities of new systems / rules, remove stale ones."""
        from .system_entities import ENTITY_CLASSES  # platform classes

        ent_reg = er.async_get(self.hass)
        for domain, add in self._add.items():
            current = self._entities.setdefault(domain, {})
            wanted = {
                (s["id"], key): label
                for s in self._systems()
                for key, label in system_entity_keys(self.hass, s).get(domain, [])
            }
            for ref in [r for r in current if r not in wanted]:
                entity = current.pop(ref)
                if entity.entity_id and ent_reg.async_get(entity.entity_id):
                    ent_reg.async_remove(entity.entity_id)
                elif entity.hass is not None:
                    self.hass.async_create_task(entity.async_remove())
            new = [
                ENTITY_CLASSES[domain](self, sid, key, label)
                for (sid, key), label in wanted.items()
                if (sid, key) not in current
            ]
            for entity in new:
                current[(entity.system_id, entity.key)] = entity
            if new:
                add(new)
        self.write_entities()

    @callback
    def write_entities(self) -> None:
        for entities in self._entities.values():
            for entity in entities.values():
                if entity.hass is not None:
                    entity.async_write_ha_state()

    @callback
    def _tick(self, _now) -> None:
        for (sid, key), entity in (self._entities.get("sensor") or {}).items():
            if key in ("min_runtime_left", "runtime_today") and entity.hass is not None:
                entity.async_write_ha_state()

    def min_runtime_left(self, sid: str) -> float:
        system = self.system(sid)
        if not system or sid not in self._started:
            return 0
        circ = self.hass.states.get(system.get("circulator") or "")
        if circ is None or circ.state != "on":
            return 0
        return max(0.0, round(self._min_s(system) - (time.monotonic() - self._started[sid])))

    def _min_s(self, system: dict) -> float:
        """The current run's minimal runtime (s): the system's, or longer
        when a new heating demand started it."""
        min_s = float(system.get("min_runtime") or 0) * 60
        return max(min_s, self._hold.get(system["id"], 0))

    async def async_set_forced(self, sid: str, on: bool) -> None:
        """The buffer tank's manual force switch: persist it, then re-drive."""
        doc = await _doc(self.hass)
        system = next((s for s in doc.get("systems", []) if s.get("id") == sid), None)
        if system is None:
            return
        system["forced"] = bool(on)
        await _save(self.hass)
        await self.async_update()

    @callback
    def _on_state(self, event: Event) -> None:
        entity_id = event.data.get("entity_id", "")
        if entity_id.startswith("climate.") and self._new_demand(event):
            self.hass.async_create_task(self.async_update())
            return
        watched = set()
        for s in self._systems():
            watched.add(s.get("contact"))
            watched.add(s.get("circulator"))
            watched.update(s.get(key) for key in TANK_SENSORS)
        watched.discard(None)
        watched.discard("")
        if entity_id.startswith(NEEDED_PREFIX) or entity_id in watched:
            self.hass.async_create_task(self.async_update())

    @callback
    def _new_demand(self, event: Event) -> bool:
        """A radiator valve starts heating: flag the buffer tanks answering
        heating demands whose scope holds it. Whether one was flagged."""
        new = event.data.get("new_state")
        old = event.data.get("old_state")
        if new is None or new.attributes.get("hvac_action") != "heating":
            return False
        if old is not None and old.attributes.get("hvac_action") == "heating":
            return False
        zones = zones_manager(self.hass)
        flagged = False
        for system in self._systems():
            if (
                system.get("type") != "buffer_tank"
                or not system.get("circulator")
                or not system.get("on_demand", True)
            ):
                continue
            scope = system.get("zones") or [GLOBAL]
            if any(zones.in_scope(event.data["entity_id"], None if z == GLOBAL else z) for z in scope):
                self._kicks.add(system["id"])
                flagged = True
                _LOGGER.debug(
                    "Homex heating: %s: new heating demand from %s",
                    system.get("name"), event.data["entity_id"],
                )
        return flagged

    def demand(self, system: dict) -> bool:
        """Whether the system's scope (global, or any of its zones) needs heat;
        never while heating is disabled globally."""
        doc = self.hass.data.get(DOMAIN, {}).get(STORE_DATA) or {}
        if not doc.get("enabled", True):
            return False
        zones = zones_manager(self.hass)
        scope = system.get("zones") or [GLOBAL]
        return any(
            zones.heating_needed(None if z == GLOBAL else z)[0] for z in scope
        )

    async def async_update(self) -> None:
        """Bring every boiler's dry contact (and tolerance) in line."""
        await _doc(self.hass)
        for system in self._systems():
            try:
                if system.get("type") == "buffer_tank" and system.get("circulator"):
                    await self._async_drive_tank(system)
                    continue
                if system.get("type") != "boiler":
                    continue
                want = self.demand(system)
                self.status[system["id"]] = {"demand": want, "want": want}
                if system.get("contact"):
                    await self._async_drive(system)
            except Exception:  # noqa: BLE001 - one system must not block others
                _LOGGER.exception("Homex heating: system %s failed", system.get("id"))
        try:
            await self._async_apply_tolerances()
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Homex heating: tolerance update failed")
        self.write_entities()

    def _active(self, system: dict) -> bool:
        """Whether the system currently runs: the boiler's dry contact or the
        tank's circulator is on (min runtime included)."""
        entity = system.get("contact") if system.get("type") == "boiler" else system.get("circulator")
        st = self.hass.states.get(entity or "")
        return st is not None and st.state == "on"

    async def _async_apply_tolerances(self) -> None:
        """Agressive mode of every system at once, so systems sharing a scope
        don't undo each other: a zone is agressive while any agressive
        system covering it runs, normal when all of them are idle. Zones no
        agressive system covers are left alone."""
        systems = [
            s for s in self._systems()
            if s.get("aggressive") and s.get("type") in ("boiler", "buffer_tank")
        ]
        if not systems:
            return
        zone_ids = [z["id"] for z in await zones_manager(self.hass).zones()]
        global_mode = None
        zone_modes: dict[str, str] = {}
        for system in systems:
            mode = "agressive" if self._active(system) else "normal"
            scope = system.get("zones") or [GLOBAL]
            covered = zone_ids if GLOBAL in scope else [z for z in scope if z in zone_ids]
            if GLOBAL in scope and global_mode != "agressive":
                global_mode = mode
            for zid in covered:
                if zone_modes.get(zid) != "agressive":
                    zone_modes[zid] = mode
        await zones_manager(self.hass).async_apply_tolerances(global_mode, zone_modes)

    async def _async_drive(self, system: dict) -> None:
        contact = system["contact"]
        st = self.hass.states.get(contact)
        if st is None or st.state in ("unknown", "unavailable"):
            return
        want = self.demand(system)
        if (st.state == "on") != want:
            domain = contact.split(".", 1)[0]
            await self.hass.services.async_call(
                domain, "turn_on" if want else "turn_off", {"entity_id": contact}, blocking=True
            )
            _LOGGER.info(
                "Homex heating: %s %s → %s", system.get("name"), contact, "on" if want else "off"
            )

    def _temp(self, entity_id: str | None) -> float | None:
        st = self.hass.states.get(entity_id) if entity_id else None
        try:
            return float(st.state) if st else None
        except (TypeError, ValueError):
            return None

    def tank_status(self, system: dict) -> dict:
        """The buffer tank's readings and, per rule, whether it asks for
        circulation (hysteresis: keeps its last state between thresholds)."""
        sid = system["id"]
        circ = self.hass.states.get(system.get("circulator") or "")
        running = circ is not None and circ.state == "on"
        temps = {key: self._temp(system.get(key)) for key in TANK_SENSORS}
        rules = system.get("rules") or []
        prev = self._rules_on.get(sid)
        if prev is None or len(prev) != len(rules):
            prev = [running] * len(rules)
        states = []
        gaps: dict[str, float | None] = {}
        by_type: dict[str, bool] = {}
        for rule, was_on in zip(rules, prev):
            on = was_on
            rtype = LEGACY_RULES.get(rule.get("type"), rule.get("type"))
            sensors = RULE_GAPS.get(rtype)
            if sensors:
                a, b = (temps[k] for k in sensors)
                gaps[rtype] = None
                if a is not None and b is not None:
                    gap = gaps[rtype] = max(0.0, round(a - b, 2))
                    if gap >= float(rule.get("delta", 0)):
                        on = True
                    elif gap < float(rule.get("tolerance", 0)):
                        on = False
            states.append(on)
            if rtype:
                by_type[rtype] = on
        self._rules_on[sid] = states
        return {
            "running": running,
            "setpoint": temps["setpoint_sensor"],
            "tank": temps["tank_sensor"],
            "flow": temps["flow_sensor"],
            "return": temps["return_sensor"],
            "rules": states,
            "rule_by_type": by_type,
            "gaps": gaps,
            "demand": self.demand(system),
            "forced": self._forced(system),
        }

    def _forced(self, system: dict) -> bool:
        """Manual force on, while heating is enabled globally."""
        doc = self.hass.data.get(DOMAIN, {}).get(STORE_DATA) or {}
        return bool(system.get("forced")) and doc.get("enabled", True)

    async def _async_drive_tank(self, system: dict) -> None:
        sid = system["id"]
        circulator = system["circulator"]
        st = self.hass.states.get(circulator)
        if st is None or st.state in ("unknown", "unavailable"):
            return
        status = self.tank_status(system)
        # A new heating demand starts the circulator once (then the minimal
        # runtime holds it); it is only answered while heat is demanded.
        kick = sid in self._kicks and system.get("on_demand", True)
        self._kicks.discard(sid)
        kick = kick and status["demand"]
        # demand(): heating enabled globally and its scope needs heat.
        want = status["forced"] or (status["demand"] and (any(status["rules"]) or kick))
        status["want"] = want
        status["kick"] = kick
        self.status[sid] = status
        running = st.state == "on"
        if kick:
            # The run lasts at least the minimal runtime from now.
            self._hold[sid] = KICK_MIN_S
            if running:
                self._started[sid] = time.monotonic()
        await self._async_drive_circulator(system, status, want, running)

    async def _async_drive_circulator(
        self, system: dict, status: dict, want: bool, running: bool
    ) -> None:
        sid = system["id"]
        circulator = system["circulator"]
        if running and sid not in self._started:
            # Started outside Homex (or before a restart): count from now.
            self._started[sid] = time.monotonic()
        if not running:
            self._started.pop(sid, None)
            if not want:
                self._hold.pop(sid, None)
        if running == want:
            return
        if running and not want:
            # Every stop waits for the minimal runtime, whatever asks for it
            # (rules satisfied, no heat demand, heating disabled).
            left = self._min_s(system) - (time.monotonic() - self._started.get(sid, 0))
            if left > 0:
                self._schedule(sid, left)
                return
        domain = circulator.split(".", 1)[0]
        await self.hass.services.async_call(
            domain, "turn_on" if want else "turn_off", {"entity_id": circulator}, blocking=True
        )
        if want:
            self._started[sid] = time.monotonic()
        else:
            self._started.pop(sid, None)
            self._hold.pop(sid, None)
        _LOGGER.info(
            "Homex heating: %s circulator %s → %s (forced %s, rules %s, new demand %s, "
            "demand %s, setpoint %s, tank %s, flow %s, return %s)",
            system.get("name"), circulator, "on" if want else "off", status["forced"],
            status["rules"], status.get("kick", False),
            status["demand"], status["setpoint"], status["tank"], status["flow"],
            status["return"],
        )

    @callback
    def _schedule(self, sid: str, delay: float) -> None:
        """Re-check once the circulator's minimal runtime has elapsed."""
        if sid in self._timers:
            return

        @callback
        def _fire(_now) -> None:
            self._timers.pop(sid, None)
            self.hass.async_create_task(self.async_update())

        self._timers[sid] = async_call_later(self.hass, delay + 1, _fire)

    async def _async_tolerance(self, system: dict, mode: str) -> None:
        """Set the tolerance mode of the system's scope: the global one (which
        sets every zone's), or each of its zones'."""
        zones = zones_manager(self.hass)
        scope = system.get("zones") or [GLOBAL]
        if GLOBAL in scope:
            if tolerance_mode(self.hass) != mode or any(
                tolerance_mode(self.hass, z["id"]) != mode for z in await zones.zones()
            ):
                await zones.async_set_tolerance(mode)
            return
        for zone_id in scope:
            if tolerance_mode(self.hass, zone_id) != mode:
                await zones.async_set_tolerance(mode, zone_id)


def _clean_system(hass: HomeAssistant, raw: dict) -> dict:
    sid = _clean_id(raw.get("id"))
    name = str(raw.get("name") or "").strip()
    stype = raw.get("type")
    if not sid or not name or stype not in SYSTEM_TYPES:
        raise vol.Invalid(tr(hass, _STRINGS, "name_id_type_required"))
    contact = str(raw.get("contact") or "")
    if contact and contact.split(".", 1)[0] not in CONTACT_DOMAINS:
        raise vol.Invalid(tr(hass, _STRINGS, "contact_domain"))
    if stype == "buffer_tank":
        return _clean_tank(hass, sid, name, raw)
    return {
        "id": sid,
        "name": name,
        "type": stype,
        "contact": contact,
        "zones": _clean_zones(raw),
        "aggressive": bool(raw.get("aggressive")),
    }


def _clean_tank(hass: HomeAssistant, sid: str, name: str, raw: dict) -> dict:
    sensors = {}
    for key in TANK_SENSORS:
        entity = str(raw.get(key) or "")
        domains = SETPOINT_DOMAINS if key == "setpoint_sensor" else ("sensor",)
        if entity and entity.split(".", 1)[0] not in domains:
            raise vol.Invalid(tr(hass, _STRINGS, "invalid_sensor", entity=entity))
        sensors[key] = entity
    circulator = str(raw.get("circulator") or "")
    if not circulator or circulator.split(".", 1)[0] not in CONTACT_DOMAINS:
        raise vol.Invalid(tr(hass, _STRINGS, "circulator_domain"))
    try:
        min_runtime = max(0.0, float(raw.get("min_runtime") or 0))
    except (TypeError, ValueError) as err:
        raise vol.Invalid(tr(hass, _STRINGS, "invalid_min_runtime")) from err
    rules = []
    labels = {
        "setpoint_sensor": tr(hass, _STRINGS, "sensor_setpoint"),
        "tank_sensor": tr(hass, _STRINGS, "sensor_tank"),
        "flow_sensor": tr(hass, _STRINGS, "sensor_flow"),
        "return_sensor": tr(hass, _STRINGS, "sensor_return"),
    }
    for rule in raw.get("rules") or []:
        rtype = LEGACY_RULES.get(rule.get("type"), rule.get("type"))
        if rtype not in RULE_GAPS:
            raise vol.Invalid(tr(hass, _STRINGS, "unknown_rule_type"))
        if any(r["type"] == rtype for r in rules):
            raise vol.Invalid(tr(hass, _STRINGS, "rule_once"))
        missing = [labels[k] for k in RULE_GAPS[rtype] if not sensors[k]]
        if missing:
            raise vol.Invalid(
                tr(hass, _STRINGS, "rule_sensors_required", sensors=", ".join(missing))
            )
        try:
            delta = float(rule.get("delta"))
            tolerance = float(rule.get("tolerance"))
        except (TypeError, ValueError) as err:
            raise vol.Invalid(tr(hass, _STRINGS, "delta_tolerance_required")) from err
        if delta <= 0 or tolerance < 0 or tolerance >= delta:
            raise vol.Invalid(tr(hass, _STRINGS, "delta_gt_tolerance"))
        rules.append({"type": rtype, "delta": delta, "tolerance": tolerance})
    return {
        "id": sid,
        "name": name,
        "type": "buffer_tank",
        **sensors,
        "circulator": circulator,
        # Runtime state of the force switch, kept across saves (see the WS).
        "forced": bool(raw.get("forced")),
        # Start the circulator on each new heating demand (default on).
        "on_demand": bool(raw.get("on_demand", True)),
        "min_runtime": min_runtime,
        "rules": rules,
        "zones": _clean_zones(raw),
        "aggressive": bool(raw.get("aggressive")),
    }


def _clean_zones(raw: dict) -> list[str]:
    # Empty / ["global"]: the global heating; else the zones served.
    zones = [str(z) for z in (raw.get("zones") or []) if z]
    return [GLOBAL] if not zones or GLOBAL in zones else list(dict.fromkeys(zones))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homex/heating/system/save",
        vol.Required("system"): dict,
        vol.Optional("create", default=False): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_heating_system_save(hass: HomeAssistant, connection, msg) -> None:
    """Create or update a heating system (upsert by id), then drive it."""
    try:
        system = _clean_system(hass, msg["system"])
    except vol.Invalid as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    doc = await _doc(hass)
    systems = doc.setdefault("systems", [])
    if msg["create"] and any(s.get("id") == system["id"] for s in systems):
        connection.send_error(
            msg["id"], "id_exists", tr(hass, _STRINGS, "system_exists", id=system["id"])
        )
        return
    previous = next((s for s in systems if s.get("id") == system["id"]), None)
    if system.get("type") == "buffer_tank":
        # The force is driven by its switch entity, not by the editor.
        system["forced"] = bool((previous or {}).get("forced"))
    doc["systems"] = [s for s in systems if s.get("id") != system["id"]] + [system]
    await _save(hass)
    manager = systems_manager(hass)
    if previous and previous.get("aggressive") and not system.get("aggressive"):
        await manager._async_tolerance(previous, "normal")
    manager.sync_entities()
    await manager.async_update()
    connection.send_result(msg["id"], {"ok": True})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homex/heating/system/delete",
        vol.Required("system_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_heating_system_delete(hass: HomeAssistant, connection, msg) -> None:
    doc = await _doc(hass)
    doc["systems"] = [s for s in doc.get("systems", []) if s.get("id") != msg["system_id"]]
    await _save(hass)
    systems_manager(hass).sync_entities()
    connection.send_result(msg["id"], {"ok": True})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "homex/heating/system/status",
        vol.Required("system_id"): str,
    }
)
@websocket_api.async_response
async def ws_heating_system_status(hass: HomeAssistant, connection, msg) -> None:
    """A buffer tank's live readings and each rule's circulation demand."""
    await _doc(hass)
    manager = systems_manager(hass)
    system = next((s for s in manager._systems() if s.get("id") == msg["system_id"]), None)
    if system is None or system.get("type") != "buffer_tank":
        connection.send_error(msg["id"], "not_found", tr(hass, _STRINGS, "system_not_found"))
        return
    connection.send_result(msg["id"], manager.tank_status(system))


WS_COMMANDS = (ws_heating_system_save, ws_heating_system_delete, ws_heating_system_status)
