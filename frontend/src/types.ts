// Shared types for the Homex panel.

// The Home Assistant frontend object passed to panels (kept loose on purpose).
export type HomeAssistant = any;

export interface Unit {
  name: string;
  devices: string[];
  switch: string;
  light: string;
  scene_on: string;
  scene_off: string;
}

export interface Group extends Unit {
  group_id: string;
  triggers: TriggerSpec[];
  dim?: boolean; // dimming enabled for this group
  dim_up_triggers?: TriggerSpec[];
  dim_down_triggers?: TriggerSpec[];
}

export interface Scene {
  key: string;
  name: string;
  config_id: string; // id in scenes.yaml, used for the HA editor link
  removable: boolean;
  orderable: boolean; // all scenes except the pinned "off" scene
  triggers: TriggerSpec[]; // triggers that activate this scene
  kind?: SceneKind; // extras only: "normal" (HA scene) or "dynamic" (animated)
  animation?: SceneAnimation; // dynamic scenes
}

export type SceneKind = "normal" | "dynamic";
export type AnimationMode = "fade_out" | "fade_in" | "pixel";
export type PixelLoop = "repeat" | "reverse" | "once";
/** A light's zone on the video, normalized 0-1: [x, y, width, height]. */
export type PixelZone = [number, number, number, number];
/** One sample of a light: [r, g, b, brightness 0-255]. */
export type PixelSample = [number, number, number, number];

/** A light of an animation and its starting state (colour, brightness %). */
export interface AnimatedLight {
  entity_id: string;
  color: [number, number, number]; // rgb (with kelvin: its preview)
  brightness: number;
  kelvin?: number; // white temperature (2000-6500 K) instead of a colour
}

/** A dynamic scene's animation. fade_in: each light rises from 1 % to its own
 * colour and brightness. fade_out: each light starts at its own colour
 * and brightness, then all fade progressively to off over `duration` seconds. */
export interface SceneAnimation {
  mode: AnimationMode;
  /** Fades: the animated lights. Pixel: the end state of a `once` loop. */
  lights: AnimatedLight[];
  duration: number; // seconds (pixel: frame_count × interval, read-only)
  // ---- pixel (animated pixel) ----
  video_id?: string;
  video_name?: string;
  interval?: number; // seconds of video between two samples
  fps?: number; // samples played per second on the lights (1/interval: real time)
  loop?: PixelLoop;
  zones?: Record<string, PixelZone>;
  frames_id?: string;
  frame_count?: number;
  first?: Record<string, PixelSample>;
  /** Freshly sampled frames (sent on save only). */
  frames?: Record<string, PixelSample[]>;
}

export type SceneStrategy = "recall_first" | "recall_last";

// A trigger is a raw Home Assistant trigger config — exactly what the
// automation editor produces (e.g. {trigger:"state",...}, {trigger:"device",...}).
export type TriggerSpec = Record<string, any>;

/** A global switch layout template (edited in the Switch Manager). Coordinates
 * are grid units on a 20x20 grid whose ORIGIN IS THE CENTER (range -10..10);
 * the shape is auto-centered on save. */
export type LayoutShape = "round" | "square" | "vrect";
export interface LayoutZone {
  n: number; // button number
  x: number;
  y: number;
  w: number;
  h: number;
}
export interface SwitchLayout {
  id: string;
  name: string;
  buttons: number;
  shape: LayoutShape;
  bounds: { x: number; y: number; w: number; h: number };
  columns: number;
  rows: number;
  colLines: number[]; // internal vertical dividers (x), length columns-1
  rowLines: number[]; // internal horizontal dividers (y), length rows-1
  // Per-cell button assignment (row-major, length columns*rows): the button
  // number in each cell, or 0 for an empty cell.
  assignments: number[];
  positions: { n: number; x: number; y: number }[]; // derived, for previews
  // Clickable zone rect per assigned button (to be clipped by the contour when
  // rendered, so round shapes don't click in the void). Center-origin coords.
  zones: LayoutZone[];
}

export type TapMode = "single" | "double" | "long";

/** A unique shutter device model (a model owning a cover entity). */
export interface ShutterModel {
  model: string;
  label: string;
  device_id: string; // sample device
  count: number;
  devices: { device_id: string; name: string }[];
}

/** One "value == state" identifier used to detect a shutter motion state,
 * stored generically so it applies to every device of the model:
 * - source "entity": a HA sensor, `{domain}.{device_slug}_{suffix}`;
 * - source "z2m": a field of the device's Zigbee2MQTT JSON state (dot path).
 * The value is matched case-insensitively. */
export interface ShutterCondition {
  source?: "entity" | "z2m" | "cover"; // absent = "entity" (older presets); cover = the cover's own state
  domain: string; // "sensor" | "binary_sensor" (entity source)
  suffix: string; // entity object-id part after the device slug (entity source)
  field?: string; // Z2M state field, e.g. "motor_run_status" (z2m source)
  state: string; // matched value (case-insensitive)
}

/** A device's Zigbee2MQTT state, flattened (see homex/z2m/state). */
export interface Z2MState {
  available: boolean; // a Z2M device and MQTT is set up
  topic: string | null;
  fields: { field: string; value: unknown }[];
}

/** A shutter device preset: how to smart-toggle a shutter model's covers. */
export interface ShutterPreset {
  id: string;
  name: string;
  model: string; // model key
  model_label: string;
  device_id: string; // reference device the actions/sensors are derived from
  smart_toggle: boolean;
  moving_up: ShutterCondition; // a single sensor = value identifier
  moving_down: ShutterCondition;
  stopped: ShutterCondition;
}

/** A unique switch/remote device model (interrupteur). */
export interface SwitchModel {
  model: string; // model key (manufacturer|model)
  label: string;
  device_id: string; // a sample device of this model (to resolve its actions)
  count: number;
}

/** An individual switch/remote device (interrupteur). */
export interface SwitchDevice {
  device_id: string;
  name: string;
  model: string; // model key
  model_label: string;
}

/** A device preset: the standard mapping (layout + tap modes + action bindings)
 * for a particular device model. Reused by every switch of that model. */
export interface DevicePreset {
  id: string;
  name: string;
  model: string; // device model key this preset applies to
  model_label: string;
  device_id: string; // a sample device (to resolve the model's actions)
  layout_id: string;
  taps: Record<string, TapMode[]>; // button -> enabled tap modes
  bindings: Record<string, Record<string, string[]>>; // tapMode -> button -> actions
}

/** A Homex action a switch button can trigger, within a room's context. */
export type HomexAction =
  | { kind: "toggle" }
  | { kind: "scene_next" }
  | { kind: "dim_up" }
  | { kind: "dim_down" }
  | { kind: "group"; group_id: string }
  | { kind: "scene"; scene_key: string }
  | { kind: "shutter_toggle"; group_id: string }
  | { kind: "shutter_open"; group_id: string }
  | { kind: "shutter_close"; group_id: string }
  | { kind: "shutter_stop"; group_id: string }
  // Heating: act on the heating zone the room belongs to.
  | { kind: "heating_mode"; mode_id: string }
  | { kind: "heating_mode_next" };

/** A global switch (Switch Management): a name, a device, and assigned rooms.
 * Its layout/taps/actions come from the Device Preset of the device's model. */
export interface SwitchButtonAction {
  room: string; // the room this action targets
  action: HomexAction;
}
export interface GlobalSwitch {
  id: string;
  name: string;
  device_id: string;
  // Which Device Preset this switch uses among those matching its model.
  // Optional/legacy: when absent, the first preset of the model is used.
  preset_id?: string;
  rooms: string[]; // assigned Homex room ids (0..n)
  // Button→action mapping: tapMode → button → { room, action }. A button does
  // one thing; the action names which of the switch's rooms it targets.
  mappings?: Record<string, Record<string, SwitchButtonAction>>;
}

/** A physical controller (interrupteur) declared on a room (switches module). */
export interface HomexSwitch {
  id: string;
  name: string;
  buttons: number; // number of buttons
  dim: boolean; // has a dimmer function
  // Visual layout: a columns x rows grid; layout is a flat list of button keys
  // ("button_1"...) or "" for an empty cell, in reading order.
  columns: number;
  rows: number;
  layout: string[];
  rooms: string[]; // associated Homex room ids (0..n)
  // Slot ("button_1".."button_N", "dim_up", "dim_down") -> its triggers.
  triggers: Record<string, TriggerSpec[]>;
}

/** Read-only triggers a room receives from switch buttons (Switches module),
 * grouped by target. Displayed alongside the editable Lights-module triggers. */
export interface SwitchTriggers {
  toggle: string[];
  scene_next: string[];
  dim_up: string[];
  dim_down: string[];
  scenes: Record<string, string[]>; // scene_key -> labels
  groups: Record<string, string[]>; // group_id -> labels
}

export interface Room extends Unit {
  entry_id: string;
  room_id: string;
  area_id: string | null;
  modules: string[];
  triggers: TriggerSpec[];
  scene_triggers: TriggerSpec[];
  dim_up_triggers: TriggerSpec[];
  dim_down_triggers: TriggerSpec[];
  scene_strategy: SceneStrategy;
  scenes: Scene[];
  switches: HomexSwitch[];
  switch_triggers?: SwitchTriggers;
  groups: Group[];
  shutter_groups?: ShutterGroup[];
  heating?: RoomHeating;
  metrics?: RoomMetrics;
}

/** Climate metrics of a room: per metric, its sensors and the rule giving the
 * room's reference value (sensor.homex_<room>_<metric>). */
export type MetricKey = "temperature" | "humidity" | "pm25" | "pm10" | "co2";
export type MetricRule = "mean" | "max" | "min";
export interface MetricSensor {
  entity_id: string;
  weight: number;
}
export interface MetricConfig {
  sensors: MetricSensor[];
  rule: MetricRule;
}
export type RoomMetrics = Partial<Record<MetricKey, MetricConfig>>;

/** A radiator of a room (Heating module) and the device preset enforced on it. */
export interface Radiator {
  device_id: string;
  preset_id: string; // heating device preset id ("" = none)
  /** Temperature sensor written to the valve (external-sensor presets). */
  external_sensor?: string;
}
export interface RoomHeating {
  radiators: Radiator[];
  /** The room's own heating switch (default on). Off: the room is Unheated,
   * whatever its zone's mode, and its valves are kept off. */
  enabled?: boolean;
}

/** A group of roller shutters (covers) in a room, with its own triggers. */
export interface ShutterGroup {
  id: string;
  name: string;
  devices: string[]; // cover entity ids
  toggle_triggers: TriggerSpec[];
  open_triggers: TriggerSpec[];
  close_triggers: TriggerSpec[];
  stop_triggers: TriggerSpec[];
  removable: boolean; // false for the default "Général" group
}

// Bubbled by editing components after a successful mutation so the panel reloads.
export const HOMEX_CHANGED = "homex-changed";

export const fireChanged = (el: HTMLElement) =>
  el.dispatchEvent(new CustomEvent(HOMEX_CHANGED, { bubbles: true, composed: true }));

/** A heating mode (Normal, Night, ...); built-in ones cannot be deleted. */
export interface HeatingPreset {
  id: string;
  name: string;
  builtin: boolean;
  unheated?: boolean; // Unheated: heating cut, unless a setpoint group gives it a temperature
}

/** Temperature setpoints (°C, per heating preset) for a set of rooms. The
 * built-in "default" group covers every room not in another group. */
export interface HeatingGroup {
  id: string;
  name: string;
  rooms: string[]; // room_id
  setpoints: Record<string, number>; // preset id → °C
  builtin: boolean;
}

/** A setting a heating device preset can fix. */
export type HeatingParamKey = "tolerance" | "mode" | "lock" | "sensor";

/** One fixed setting: the device's entity (domain + suffix after the device
 * slug, valid for every device of the model) and the value to set. */
export interface HeatingParam {
  domain: string;
  suffix: string;
  value: string | number; // tolerance: its "normal" tolerance mode value
  value_agressive?: number; // tolerance only: the "agressive" mode value
}

/** Settings fixed on every device of a thermostat model. */
export interface HeatingDevicePreset {
  id: string;
  name: string;
  model: string; // "manufacturer|model"
  device_id: string; // reference device
  params: Partial<Record<HeatingParamKey, HeatingParam>>;
  /** The device's number entity receiving an external temperature: set when
   * the preset makes the valve use an external sensor. */
  external_input?: { domain: "number"; suffix: string } | null;
}

/** A thermostat model (devices owning a climate entity). */
export interface HeatingModel {
  model: string;
  label: string;
  count: number;
  devices: { device_id: string; name: string }[];
}

/** Outcome of applying a device preset, per device. */
export interface HeatingApplyResult {
  device_id: string;
  name: string;
  applied: HeatingParamKey[];
  failed: { param: HeatingParamKey; error: string }[];
}

/** A heating zone: rooms running their own heating mode, changed by its
 * select entity, its per-mode triggers or Switch Manager actions. The
 * built-in "default" zone holds every room not in another zone. */
export interface HeatingZone {
  id: string;
  name: string;
  rooms: string[]; // room_id
  mode: string; // active heating mode id
  triggers: Record<string, TriggerSpec[]>; // mode id → triggers
  builtin: boolean;
}

/** A heating system: a boiler drives its dry contact (switch) from the heating
 * demand of its scope (global or zones); a heat pump has no behaviour yet. */
/** Buffer tank circulation rule on a temperature gap (setpoint - tank, or
 * flow - return): circulate once gap >= delta, stop once gap < tolerance. */
export interface CirculationRule {
  type: "setpoint_tank" | "flow_return";
  delta: number;
  tolerance: number;
}

export interface HeatingSystem {
  id: string;
  name: string;
  type: "boiler" | "heat_pump" | "buffer_tank";
  contact?: string; // boiler: dry contact entity (switch.* / input_boolean.*)
  zones?: string[]; // boiler: ["global"] or zone ids
  aggressive?: boolean; // boiler: tolerance "agressive" while the contact is on
  // Buffer tank
  setpoint_sensor?: string;
  tank_sensor?: string;
  flow_sensor?: string;
  return_sensor?: string;
  circulator?: string;
  forced?: boolean; // manual force, driven by switch.homex_system_<id>_force
  min_runtime?: number; // minutes
  on_demand?: boolean; // start the circulator on each new heating demand (default true)
  rules?: CirculationRule[];
}

/** A buffer tank's live readings and each rule's circulation demand. */
export interface TankStatus {
  running: boolean;
  setpoint: number | null;
  tank: number | null;
  flow: number | null;
  return: number | null;
  rules: boolean[];
  demand: boolean; // heating enabled and some radiator needs heat
  forced: boolean; // manual force on (and heating enabled)
}

// -- 3D Builder ----------------------------------------------------------------

/** A point of the plan, in centimetres. */
export type PlanPoint = [number, number];

/** A room outline on a level, optionally mapped to a Homex room. */
export interface PlanShape {
  id: string;
  room_id: string | null;
  name: string;
  points: PlanPoint[];
}

/** opening: a gap in the wall (no joinery), to take out a partition or part of it. */
export type OpeningType = "door" | "sliding_door" | "window" | "glass_door" | "opening";

/** A door / sliding door / window / glass door set in a room's wall (edge `edge` of room
 * outline `shape`), centred at ratio `t` along it, `width` cm wide. */
export interface PlanOpening {
  id: string;
  type: OpeningType;
  shape: string;
  edge: number;
  t: number;
  width: number;
  /** Door: hinge on the other end. */
  flip?: boolean;
  /** Door: opens to the other side of the wall. */
  out?: boolean;
  /** Window / glass door: the roller shutter (cover entity) fitted on it. */
  cover?: string | null;
  /** Look: door plain / panel / glazed, sliding door plain / glazed / pocket,
   * window and glass door casement / tilt / fixed / sliding. */
  style?: string;
  /** Frame / leaf colour (CSS colour), unset: default. */
  color?: string;
  /** The fitted shutter: roller (default) or hinged, and its colour. */
  cover_type?: ShutterType;
  cover_color?: string;
}

export type ShutterType = "roller" | "hinged";
export type StairShape = "straight" | "l" | "u" | "spiral";

/** A radiator on the plan: a `length` cm long body centred at x, y (cm),
 * turned by `angle` degrees; `device_id` is the room's radiator device. */
export interface PlanRadiator {
  id: string;
  device_id: string;
  x: number;
  y: number;
  angle: number;
  length: number;
  /** panel (default): a normal, low radiator; tall: a full-height one. */
  kind?: RadiatorKind;
}
export type RadiatorKind = "panel" | "tall";
/** Default width (cm) of a newly placed radiator of each kind. */
export const RADIATOR_LENGTH: Record<RadiatorKind, number> = { panel: 80, tall: 50 };

/** Stairs: an axis-aligned rectangle (cm), climbing towards `dir`. */
export interface PlanStair {
  id: string;
  x: number;
  y: number;
  w: number;
  h: number;
  dir: "up" | "down" | "left" | "right";
  /** Leads up to the floor above (default) or down to the floor below. */
  goes?: "up" | "down";
  /** Straight (default), quarter turn (L), half turn (U) or spiral. */
  shape?: StairShape;
  /** L / U / spiral: turns to the right (default) or to the left. */
  turn?: "left" | "right";
  color?: string;
}

export type LightKind = "point" | "linear";
export type LightMount = "ceiling" | "floor" | "wall";
/** projector: a single adjustable spot head (one point only). */
export type LightType = "ceiling_light" | "pendant" | "spot" | "projector" | "sconce" | "floor_lamp" | "table_lamp" | "led_strip";

/** A light on the plan: one HA light made of spots (`points`) or of strips
 * (`lines`), mounted on the ceiling, on the floor or on a wall. */
export interface PlanLight {
  id: string;
  entity_id: string;
  kind: LightKind;
  mount: LightMount;
  points: PlanPoint[];
  lines: [PlanPoint, PlanPoint][];
  /** Fixture: depends on the mount; a LED strip is linear, the rest point. */
  type?: LightType;
  /** Fixture style: round (default) or square body, with a lampshade, colour. */
  shape?: "round" | "square";
  shade?: boolean;
  color?: string;
}

export interface PlanLevel {
  id: string;
  name: string;
  /** Level number (0 = ground floor, negative = basements). */
  level: number;
  floor_id: string | null;
  rooms: PlanShape[];
  openings?: PlanOpening[];
  stairs?: PlanStair[];
  radiators?: PlanRadiator[];
  lights?: PlanLight[];
}

/** The house plan: levels sorted by level number. */
export interface Plan {
  levels: PlanLevel[];
  /** Shown in the Homex dashboard (its 3D tab) once published from the 3D view. */
  published?: boolean;
}

// -- Presence simulator -------------------------------------------------------

export type PresenceRoutineKey = "morning" | "lunch" | "afternoon" | "evening" | "night";
export type PresenceActionKind = "light" | "blink" | "off" | "shutter";

/** One step of a presence routine (times "HH:MM"). */
export interface PresenceAction {
  id: string;
  kind: PresenceActionKind;
  room_id: string;
  start: string;
  end?: string; // light: off time (before start = the next day)
  count?: number; // blink: on/off cycles
  duration?: number; // blink: minutes
  group_id?: string; // shutter: the room's shutter group
  action?: "open" | "close"; // shutter
}

export interface PresenceRoutine {
  enabled: boolean;
  actions: PresenceAction[];
}

export interface PresenceEvent {
  at: string; // ISO datetime
  kind: "on" | "off" | "force_off" | "open" | "close";
  room_id: string;
  group_id: string | null;
  routine: PresenceRoutineKey;
  action_id: string;
  done: boolean;
}

export interface PresenceState {
  enabled: boolean;
  jitter: number; // minutes
  routines: Record<PresenceRoutineKey, PresenceRoutine>;
  schedule: PresenceEvent[];
}
