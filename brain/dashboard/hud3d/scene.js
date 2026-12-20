/**
 * JARVIS Milestone 36 — Interactive 3D HUD (Three.js)
 * Clean, minimal blue-and-white aesthetic with matte/wireframe geometry,
 * OrbitControls, live WebSocket state sync, anchored telemetry cards,
 * optional custom .glb prototype model loader, and Low Power / 2D Only toggle.
 */

const STORAGE_LOW_POWER_KEY = "jarvis_hud3d_low_power";

// Aesthetic palette matching Milestone 9 dashboard
const PALETTE = {
  bg: 0xf4f7fb,
  gridMain: 0xdbe4f0,
  gridSub: 0xe8eff7,
  surface: 0xffffff,
  surfaceTint: 0xeff6ff,
  blue: 0x2563eb,
  blueSoft: 0x60a5fa,
  blueLight: 0x93c5fd,
  sky: 0x0284c7,
  indigo: 0x4f46e5,
  gray: 0x94a3b8,
  graySoft: 0xcbd5e1,
  amber: 0xd97706,
  amberLight: 0xfcd34d,
  red: 0xdc2626,
  lineIdle: 0xcbd5e1,
  lineOnline: 0x60a5fa,
  linePaused: 0xfbbf24,
};

// Fixed node slots around the central Jarvis hub
const NODE_SLOTS = [
  { key: "laptop", label: "Laptop", types: ["pc", "laptop"], pos: [-3.3, 0.25, 1.3] },
  { key: "phone", label: "Android Phone", types: ["android", "phone"], pos: [3.2, 0.25, 1.4] },
  { key: "wristband", label: "ESP32 Wristband", types: ["wristband"], pos: [-2.6, 0.65, -2.5] },
  { key: "tv", label: "Smart TV", types: ["smart_tv", "tv"], pos: [2.7, 0.55, -2.5] },
];

const DEFAULT_CAMERA_POS = { x: 0, y: 4.3, z: 8.6 };
const DEFAULT_TARGET = { x: 0, y: 0.3, z: 0 };

// DOM refs
const hudStage = document.getElementById("hudStage");
const hudCanvas = document.getElementById("hudCanvas");
const hudOverlayLayer = document.getElementById("hudOverlayLayer");
const hud2dView = document.getElementById("hud2dView");
const hud2dCore = document.getElementById("hud2dCore");
const hud2dCoreState = document.getElementById("hud2dCoreState");
const hud2dDevices = document.getElementById("hud2dDevices");
const hud2dTelemetry = document.getElementById("hud2dTelemetry");
const hudBrandDot = document.getElementById("hudBrandDot");
const hudStateBadge = document.getElementById("hudStateBadge");
const lowPowerToggle = document.getElementById("lowPowerToggle");
const lowPowerLabel = document.getElementById("lowPowerLabel");
const renderModeText = document.getElementById("renderModeText");
const wsDot = document.getElementById("wsDot");
const wsStatusText = document.getElementById("wsStatusText");
const resetViewBtn = document.getElementById("resetViewBtn");
const hudPanel = document.getElementById("hudPanel");
const panelToggleBtn = document.getElementById("panelToggleBtn");
const panelDevices = document.getElementById("panelDevices");
const panelTelemetry = document.getElementById("panelTelemetry");
const panelRobot = document.getElementById("panelRobot");
const hudRobotEstopBtn = document.getElementById("hudRobotEstopBtn");
const hudRobotResetBtn = document.getElementById("hudRobotResetBtn");
const modelSelect = document.getElementById("modelSelect");
const modelStatus = document.getElementById("modelStatus");

// Live state store
const state = {
  jarvisState: "Idle",
  devices: [],
  deviceStatusMap: {}, // key -> { status: "online"|"offline"|"paused", label, sub }
  telemetry: new Map(), // topic -> reading dict
  lowPower: readStoredLowPower(),
  threeReady: false,
  customModelUrl: "",
  wsConnected: false,
  robot: null,
  robotAnim: {
    startX: 0,
    startY: 0,
    startHeading: 0,
    targetX: 0,
    targetY: 0,
    targetHeading: 0,
    startTimeMs: 0,
    durationMs: 0,
  },
};

// Three.js references (initialized lazily when 3D mode is active)
let THREE = null;
let OrbitControls = null;
let GLTFLoader = null;
let renderer = null;
let scene = null;
let camera = null;
let controls = null;
let rafId = null;
let resizeObserver = null;
let tempVec = null;

// Scene object refs
let proceduralCoreGroup = null;
let coreSphere = null;
let coreWire = null;
let coreRingA = null;
let coreRingB = null;
let customModelGroup = null;
const deviceNodes = new Map(); // slot.key -> { group, glowMats, labelEl, line, slot, anchorPos }
const telemetryOverlays = new Map(); // topic -> { el, anchorVec }
let telemetryOrbitGroup = null;
let robotGroup = null;
let robotBodyMat = null;
let robotNoseMat = null;
let robotTrailLine = null;

function readStoredLowPower() {
  try {
    return window.localStorage.getItem(STORAGE_LOW_POWER_KEY) === "1";
  } catch {
    return false;
  }
}

function saveLowPower(val) {
  try {
    window.localStorage.setItem(STORAGE_LOW_POWER_KEY, val ? "1" : "0");
  } catch {
    // ignore storage errors
  }
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text == null ? "" : String(text);
  return div.innerHTML;
}

function normalizeStateKey(rawState) {
  const s = String(rawState || "Idle").toLowerCase();
  if (s.includes("listen")) return "listening";
  if (s.includes("think")) return "thinking";
  if (s.includes("speak")) return "speaking";
  if (s.includes("offline")) return "offline";
  return "idle";
}

function shortTopicName(topic) {
  const parts = String(topic || "sensor").split("/").filter(Boolean);
  if (parts.length >= 2) {
    return parts.slice(-2).join(" / ");
  }
  return parts[0] || "sensor";
}

function formatReadingValue(reading) {
  if (reading == null) return "—";
  if (typeof reading.value_numeric === "number" && Number.isFinite(reading.value_numeric)) {
    const val = reading.value_numeric;
    return Number.isInteger(val) ? String(val) : val.toFixed(1);
  }
  const raw = String(reading.value_raw || "—").trim();
  return raw.length > 18 ? raw.slice(0, 17) + "…" : raw;
}

function inferUnit(topic) {
  const t = String(topic || "").toLowerCase();
  if (t.includes("temp")) return "°C";
  if (t.includes("humid")) return "%";
  if (t.includes("volt")) return "V";
  if (t.includes("curr") || t.includes("amp")) return "A";
  if (t.includes("dist")) return "cm";
  if (t.includes("batt")) return "%";
  return "";
}

function resolveDeviceSlotStatuses(devices) {
  const out = {};
  for (const slot of NODE_SLOTS) {
    const matches = (devices || []).filter((d) => {
      const dtype = String(d.device_type || "").toLowerCase();
      const did = String(d.device_id || "").toLowerCase();
      if (slot.types.includes(dtype)) return true;
      if (slot.key === "wristband" && did.includes("wristband")) return true;
      if (slot.key === "tv" && (did.includes("tv") || dtype.includes("media_player"))) return true;
      return false;
    });

    if (matches.length === 0) {
      out[slot.key] = { status: "offline", label: slot.label, sub: "Offline" };
      continue;
    }

    const anyPaused = matches.some((m) => Boolean(m.is_paused));
    const anyOnline = matches.some((m) => Boolean(m.online));
    const primary = matches.find((m) => m.online) || matches.find((m) => m.is_paused) || matches[0];

    let status = "offline";
    let sub = "Offline";
    if (anyPaused) {
      status = "paused";
      sub = "Paused";
    } else if (anyOnline) {
      status = "online";
      sub = "Online";
    }

    out[slot.key] = {
      status,
      label: slot.label,
      sub,
      deviceLabel: primary.label || primary.device_id || slot.label,
    };
  }
  return out;
}

// ---------------- UI & 2D Rendering ----------------

function updateStateUI() {
  const key = normalizeStateKey(state.jarvisState);
  const label = state.jarvisState || "Idle";
  hudStateBadge.textContent = label;
  hudStateBadge.className = "hud-state-pill" + (key === "offline" ? " offline" : "");
  hudBrandDot.className = "hud-brand-dot" + (key !== "idle" ? ` ${key}` : "");
  hud2dCoreState.textContent = label;
  hud2dCore.className = "hud-2d-core" + (key !== "idle" ? ` ${key}` : "");
}

function updateDeviceUI() {
  state.deviceStatusMap = resolveDeviceSlotStatuses(state.devices);

  // Floating side panel list
  panelDevices.innerHTML = NODE_SLOTS.map((slot) => {
    const info = state.deviceStatusMap[slot.key];
    return `
      <div class="hud-mini-row">
        <span class="hud-mini-left">
          <span class="status-dot ${info.status}"></span>
          <span>${escapeHtml(slot.label)}</span>
        </span>
        <span style="font-size:0.72rem;font-weight:600;color:${
          info.status === "online" ? "#1d4ed8" : info.status === "paused" ? "#d97706" : "#64748b"
        };">${escapeHtml(info.sub)}</span>
      </div>`;
  }).join("");

  // 2D fallback cards
  hud2dDevices.innerHTML = NODE_SLOTS.map((slot) => {
    const info = state.deviceStatusMap[slot.key];
    return `
      <div class="hud-2d-node ${info.status}">
        <div>
          <div class="hud-2d-node-title">${escapeHtml(slot.label)}</div>
          <div class="hud-2d-node-sub">${escapeHtml(info.deviceLabel || slot.label)}</div>
        </div>
        <span style="display:inline-flex;align-items:center;gap:6px;font-size:0.78rem;font-weight:600;">
          <span class="status-dot ${info.status}"></span>
          ${escapeHtml(info.sub)}
        </span>
      </div>`;
  }).join("");

  // Sync 3D nodes if initialized
  if (state.threeReady) {
    applyDeviceNodeMaterials();
  }
}

function buildTelemetryCardInner(reading) {
  const isAlert = Boolean(reading.alert_active);
  const unit = inferUnit(reading.topic);
  const valueText = formatReadingValue(reading) + (unit && typeof reading.value_numeric === "number" ? ` ${unit}` : "");
  const alertText = reading.alert_label || "ALERT";
  return `
    <div class="telemetry-card-head">
      <span class="telemetry-topic" title="${escapeHtml(reading.topic)}">${escapeHtml(shortTopicName(reading.topic))}</span>
      <span class="status-dot ${isAlert ? "alert" : "online"}"></span>
    </div>
    <div class="telemetry-value">${escapeHtml(valueText)}</div>
    ${isAlert ? `<span class="telemetry-alert-badge">${escapeHtml(alertText)}</span>` : ""}
  `;
}

function updateTelemetryUI() {
  const entries = Array.from(state.telemetry.values()).sort((a, b) => a.topic.localeCompare(b.topic));

  if (entries.length === 0) {
    panelTelemetry.innerHTML = '<p class="hud-empty">Waiting for USB Serial / MQTT sensor stream…</p>';
    hud2dTelemetry.innerHTML = "";
  } else {
    panelTelemetry.innerHTML = entries
      .map((r) => {
        const isAlert = Boolean(r.alert_active);
        const unit = inferUnit(r.topic);
        const val = formatReadingValue(r) + (unit && typeof r.value_numeric === "number" ? ` ${unit}` : "");
        return `
          <div class="hud-mini-row ${isAlert ? "is-alert" : ""}">
            <span class="hud-mini-left">
              <span class="status-dot ${isAlert ? "alert" : "online"}"></span>
              <span title="${escapeHtml(r.topic)}">${escapeHtml(shortTopicName(r.topic))}</span>
            </span>
            <strong>${escapeHtml(val)}</strong>
          </div>`;
      })
      .join("");

    hud2dTelemetry.innerHTML = entries
      .map(
        (r) => `<div class="telemetry-card ${r.alert_active ? "is-alert" : ""}">${buildTelemetryCardInner(r)}</div>`
      )
      .join("");
  }

  // Sync anchored 3D telemetry overlays
  syncTelemetryOverlays(entries);
}

function syncTelemetryOverlays(entries) {
  if (!state.threeReady) return;

  const activeTopics = new Set(entries.map((r) => r.topic));
  // Remove stale overlays
  for (const [topic, item] of telemetryOverlays.entries()) {
    if (!activeTopics.has(topic)) {
      item.el.remove();
      telemetryOverlays.delete(topic);
    }
  }

  const count = entries.length;
  const radius = 1.95;
  entries.forEach((reading, idx) => {
    const angle = (idx / Math.max(count, 1)) * Math.PI * 2 - Math.PI / 2;
    const x = Math.cos(angle) * radius;
    const z = Math.sin(angle) * radius;
    const y = 1.65 + (idx % 2) * 0.45;

    let item = telemetryOverlays.get(reading.topic);
    if (!item) {
      const el = document.createElement("div");
      el.className = "telemetry-card";
      hudOverlayLayer.appendChild(el);
      item = { el, anchorVec: new THREE.Vector3(x, y, z) };
      telemetryOverlays.set(reading.topic, item);
    } else {
      item.anchorVec.set(x, y, z);
    }

    item.el.className = "telemetry-card" + (reading.alert_active ? " is-alert" : "");
    item.el.innerHTML = buildTelemetryCardInner(reading);
  });
}

function updateWsIndicator(connected, text) {
  state.wsConnected = connected;
  wsDot.className = "status-dot" + (connected ? " online" : "");
  wsStatusText.textContent = text;
}

// ---------------- Three.js Scene Construction ----------------

async function initThreeIfNeeded() {
  if (state.threeReady) return true;
  try {
    const [threeMod, orbitMod, gltfMod] = await Promise.all([
      import("three"),
      import("three/addons/controls/OrbitControls.js"),
      import("three/addons/loaders/GLTFLoader.js"),
    ]);
    THREE = threeMod;
    OrbitControls = orbitMod.OrbitControls;
    GLTFLoader = gltfMod.GLTFLoader;
  } catch (err) {
    console.warn("Three.js CDN unavailable; falling back to 2D Only mode.", err);
    renderModeText.textContent = "2D Mode (3D unavailable)";
    setLowPowerMode(true, { persist: false });
    return false;
  }

  tempVec = new THREE.Vector3();

  renderer = new THREE.WebGLRenderer({
    canvas: hudCanvas,
    antialias: true,
    alpha: true,
    powerPreference: "low-power",
  });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.75));
  renderer.outputColorSpace = THREE.SRGBColorSpace;

  scene = new THREE.Scene();
  scene.fog = new THREE.Fog(PALETTE.bg, 14, 28);

  camera = new THREE.PerspectiveCamera(42, 1, 0.1, 60);
  camera.position.set(DEFAULT_CAMERA_POS.x, DEFAULT_CAMERA_POS.y, DEFAULT_CAMERA_POS.z);

  controls = new OrbitControls(camera, hudCanvas);
  controls.target.set(DEFAULT_TARGET.x, DEFAULT_TARGET.y, DEFAULT_TARGET.z);
  controls.enableDamping = true;
  controls.dampingFactor = 0.08;
  controls.minDistance = 3.2;
  controls.maxDistance = 18;
  controls.maxPolarAngle = Math.PI * 0.49;
  controls.update();

  // Crisp soft blue-and-white studio lighting (no expensive shadows)
  const hemiLight = new THREE.HemisphereLight(0xffffff, 0xdbeafe, 1.25);
  scene.add(hemiLight);

  const keyLight = new THREE.DirectionalLight(0xffffff, 0.95);
  keyLight.position.set(6, 10, 7);
  scene.add(keyLight);

  const rimLight = new THREE.DirectionalLight(0xbfdbfe, 0.55);
  rimLight.position.set(-7, 4, -6);
  scene.add(rimLight);

  // Subtle floor grid & concentric reference rings
  const grid = new THREE.GridHelper(14, 14, PALETTE.gridMain, PALETTE.gridSub);
  grid.position.y = -0.65;
  scene.add(grid);

  const innerFloorRing = new THREE.Mesh(
    new THREE.RingGeometry(1.92, 1.98, 64),
    new THREE.MeshBasicMaterial({ color: 0xbfdbfe, side: THREE.DoubleSide, transparent: true, opacity: 0.7 })
  );
  innerFloorRing.rotation.x = -Math.PI / 2;
  innerFloorRing.position.y = -0.64;
  scene.add(innerFloorRing);

  const outerFloorRing = new THREE.Mesh(
    new THREE.RingGeometry(3.52, 3.57, 72),
    new THREE.MeshBasicMaterial({ color: 0xdbe4f0, side: THREE.DoubleSide, transparent: true, opacity: 0.85 })
  );
  outerFloorRing.rotation.x = -Math.PI / 2;
  outerFloorRing.position.y = -0.64;
  scene.add(outerFloorRing);

  // Build central procedural audio sphere & custom GLB mount
  buildCentralHub();

  // Build device nodes around the hub
  buildDeviceNodes();

  telemetryOrbitGroup = new THREE.Group();
  scene.add(telemetryOrbitGroup);

  // Build virtual rover mesh + path trail (Milestone 43)
  buildRobotNode();

  state.threeReady = true;
  handleResize();

  if (typeof ResizeObserver !== "undefined") {
    resizeObserver = new ResizeObserver(handleResize);
    resizeObserver.observe(hudStage);
  }
  window.addEventListener("resize", handleResize);

  // Sync existing data into freshly built 3D scene
  applyDeviceNodeMaterials();
  syncTelemetryOverlays(Array.from(state.telemetry.values()));
  updateRobotUI();

  if (state.customModelUrl) {
    loadCustomGlb(state.customModelUrl);
  }

  startRenderLoop();
  return true;
}

function buildCentralHub() {
  proceduralCoreGroup = new THREE.Group();
  proceduralCoreGroup.position.set(0, 0.45, 0);
  scene.add(proceduralCoreGroup);

  // Matte white-blue inner audio sphere
  const sphereGeo = new THREE.IcosahedronGeometry(0.76, 3);
  const sphereMat = new THREE.MeshStandardMaterial({
    color: PALETTE.surface,
    emissive: PALETTE.blue,
    emissiveIntensity: 0.14,
    roughness: 0.35,
    metalness: 0.08,
  });
  coreSphere = new THREE.Mesh(sphereGeo, sphereMat);
  proceduralCoreGroup.add(coreSphere);

  // Crisp wireframe overlay cage
  const wireGeo = new THREE.IcosahedronGeometry(0.95, 1);
  const wireMat = new THREE.MeshBasicMaterial({
    color: PALETTE.blueSoft,
    wireframe: true,
    transparent: true,
    opacity: 0.55,
  });
  coreWire = new THREE.Mesh(wireGeo, wireMat);
  proceduralCoreGroup.add(coreWire);

  // Minimal orbital rings
  const ringMatA = new THREE.MeshBasicMaterial({
    color: PALETTE.blue,
    transparent: true,
    opacity: 0.4,
  });
  coreRingA = new THREE.Mesh(new THREE.TorusGeometry(1.22, 0.014, 8, 64), ringMatA);
  coreRingA.rotation.x = Math.PI / 2.25;
  proceduralCoreGroup.add(coreRingA);

  const ringMatB = new THREE.MeshBasicMaterial({
    color: PALETTE.blueLight,
    transparent: true,
    opacity: 0.55,
  });
  coreRingB = new THREE.Mesh(new THREE.TorusGeometry(1.38, 0.01, 8, 64), ringMatB);
  coreRingB.rotation.x = Math.PI / 3;
  coreRingB.rotation.y = Math.PI / 5;
  proceduralCoreGroup.add(coreRingB);

  // Custom .glb mount group (replaces procedural core when loaded)
  customModelGroup = new THREE.Group();
  customModelGroup.position.set(0, 0.35, 0);
  customModelGroup.visible = false;
  scene.add(customModelGroup);
}

function makeMatteBodyMat() {
  return new THREE.MeshStandardMaterial({
    color: 0xffffff,
    roughness: 0.5,
    metalness: 0.08,
  });
}

function makeAccentMat() {
  return new THREE.MeshStandardMaterial({
    color: PALETTE.graySoft,
    emissive: PALETTE.gray,
    emissiveIntensity: 0.12,
    roughness: 0.35,
    metalness: 0.12,
  });
}

function makeWireMat() {
  return new THREE.LineBasicMaterial({
    color: PALETTE.graySoft,
    transparent: true,
    opacity: 0.75,
  });
}

function addCrispEdges(mesh, lineMat) {
  const edges = new THREE.EdgesGeometry(mesh.geometry);
  const line = new THREE.LineSegments(edges, lineMat);
  mesh.add(line);
  return line;
}

function createProceduralDeviceMesh(key) {
  const group = new THREE.Group();
  const bodyMat = makeMatteBodyMat();
  const accentMat = makeAccentMat();
  const wireMat = makeWireMat();
  const glowMats = [accentMat];

  if (key === "laptop") {
    const base = new THREE.Mesh(new THREE.BoxGeometry(1.05, 0.07, 0.72), bodyMat);
    addCrispEdges(base, wireMat);
    group.add(base);

    const screen = new THREE.Mesh(new THREE.BoxGeometry(1.02, 0.64, 0.05), bodyMat);
    screen.position.set(0, 0.34, -0.34);
    screen.rotation.x = -0.18;
    addCrispEdges(screen, wireMat);
    group.add(screen);

    const display = new THREE.Mesh(new THREE.PlaneGeometry(0.9, 0.52), accentMat);
    display.position.set(0, 0, 0.028);
    screen.add(display);
  } else if (key === "phone") {
    const chassis = new THREE.Mesh(new THREE.BoxGeometry(0.42, 0.82, 0.06), bodyMat);
    chassis.position.y = 0.25;
    addCrispEdges(chassis, wireMat);
    group.add(chassis);

    const screen = new THREE.Mesh(new THREE.PlaneGeometry(0.35, 0.68), accentMat);
    screen.position.set(0, 0, 0.033);
    chassis.add(screen);
  } else if (key === "wristband") {
    const band = new THREE.Mesh(new THREE.TorusGeometry(0.28, 0.055, 10, 28), bodyMat);
    band.rotation.x = Math.PI / 2;
    group.add(band);

    const module = new THREE.Mesh(new THREE.BoxGeometry(0.24, 0.14, 0.34), bodyMat);
    module.position.set(0, 0.02, 0.27);
    addCrispEdges(module, wireMat);
    group.add(module);

    const face = new THREE.Mesh(new THREE.PlaneGeometry(0.18, 0.24), accentMat);
    face.rotation.x = -Math.PI / 2;
    face.position.set(0, 0.072, 0);
    module.add(face);
  } else {
    // Smart TV
    const panel = new THREE.Mesh(new THREE.BoxGeometry(1.36, 0.8, 0.07), bodyMat);
    panel.position.y = 0.32;
    addCrispEdges(panel, wireMat);
    group.add(panel);

    const screen = new THREE.Mesh(new THREE.PlaneGeometry(1.22, 0.66), accentMat);
    screen.position.set(0, 0, 0.038);
    panel.add(screen);

    const standNeck = new THREE.Mesh(new THREE.BoxGeometry(0.12, 0.24, 0.06), bodyMat);
    standNeck.position.set(0, -0.18, 0);
    group.add(standNeck);

    const standFoot = new THREE.Mesh(new THREE.BoxGeometry(0.58, 0.04, 0.28), bodyMat);
    standFoot.position.set(0, -0.3, 0);
    addCrispEdges(standFoot, wireMat);
    group.add(standFoot);
  }

  // Subtle status ring underneath node
  const padMat = new THREE.MeshBasicMaterial({
    color: PALETTE.graySoft,
    transparent: true,
    opacity: 0.45,
    side: THREE.DoubleSide,
  });
  const pad = new THREE.Mesh(new THREE.RingGeometry(0.52, 0.6, 32), padMat);
  pad.rotation.x = -Math.PI / 2;
  pad.position.y = -0.38;
  group.add(pad);
  glowMats.push(padMat);

  return { group, glowMats, wireMat };
}

function buildDeviceNodes() {
  for (const slot of NODE_SLOTS) {
    const { group, glowMats, wireMat } = createProceduralDeviceMesh(slot.key);
    group.position.set(slot.pos[0], slot.pos[1], slot.pos[2]);
    // Face lightly toward the central hub
    group.lookAt(0, slot.pos[1], 0);
    scene.add(group);

    // Connector line from hub to node
    const lineGeo = new THREE.BufferGeometry().setFromPoints([
      new THREE.Vector3(0, 0.12, 0),
      new THREE.Vector3(slot.pos[0], slot.pos[1] - 0.1, slot.pos[2]),
    ]);
    const lineMat = new THREE.LineBasicMaterial({
      color: PALETTE.lineIdle,
      transparent: true,
      opacity: 0.55,
    });
    const line = new THREE.Line(lineGeo, lineMat);
    scene.add(line);

    // Anchored HTML pill label
    const labelEl = document.createElement("div");
    labelEl.className = "node-label offline";
    labelEl.innerHTML = `<span class="status-dot"></span><span>${escapeHtml(slot.label)}</span>`;
    hudOverlayLayer.appendChild(labelEl);

    deviceNodes.set(slot.key, {
      slot,
      group,
      glowMats,
      wireMat,
      line,
      labelEl,
      anchorPos: new THREE.Vector3(slot.pos[0], slot.pos[1] + 0.92, slot.pos[2]),
    });
  }
}

function buildRobotNode() {
  robotGroup = new THREE.Group();
  robotBodyMat = new THREE.MeshStandardMaterial({
    color: PALETTE.blue,
    roughness: 0.35,
    metalness: 0.15,
  });
  robotNoseMat = new THREE.MeshStandardMaterial({
    color: PALETTE.surface,
    emissive: PALETTE.blueSoft,
    emissiveIntensity: 0.35,
    roughness: 0.25,
  });
  const chassis = new THREE.Mesh(new THREE.BoxGeometry(0.62, 0.18, 0.44), robotBodyMat);
  chassis.position.y = 0.09;
  addCrispEdges(chassis, new THREE.LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.8 }));
  robotGroup.add(chassis);

  // Forward heading arrow cone pointing along +X
  const nose = new THREE.Mesh(new THREE.ConeGeometry(0.11, 0.24, 4), robotNoseMat);
  nose.rotation.z = -Math.PI / 2;
  nose.position.set(0.42, 0.11, 0);
  robotGroup.add(nose);

  const wheelGeo = new THREE.CylinderGeometry(0.09, 0.09, 0.07, 16);
  wheelGeo.rotateX(Math.PI / 2);
  const wheelMat = new THREE.MeshStandardMaterial({ color: 0x334155, roughness: 0.7 });
  [
    [0.2, 0.0, 0.24],
    [0.2, 0.0, -0.24],
    [-0.2, 0.0, 0.24],
    [-0.2, 0.0, -0.24],
  ].forEach(([wx, wy, wz]) => {
    const w = new THREE.Mesh(wheelGeo, wheelMat);
    w.position.set(wx, wy, wz);
    robotGroup.add(w);
  });

  robotGroup.position.set(0, -0.56, 0);
  scene.add(robotGroup);

  const trailGeo = new THREE.BufferGeometry().setFromPoints([
    new THREE.Vector3(0, -0.61, 0),
    new THREE.Vector3(0, -0.61, 0),
  ]);
  const trailMat = new THREE.LineBasicMaterial({ color: PALETTE.blueSoft, transparent: true, opacity: 0.75 });
  robotTrailLine = new THREE.Line(trailGeo, trailMat);
  scene.add(robotTrailLine);
}

function updateRobotUI() {
  const r = state.robot;
  if (!panelRobot) return;
  if (!r) {
    panelRobot.innerHTML = '<p class="hud-empty">Simulator ready at (0.00, 0.00, 0°)</p>';
    return;
  }
  const tel = r.telemetry || {};
  const pose = tel.pose || { x: 0, y: 0, heading_deg: 0 };
  const estop = Boolean(r.estop_active);
  if (hudRobotResetBtn) hudRobotResetBtn.hidden = !estop;
  if (hudRobotEstopBtn) {
    hudRobotEstopBtn.textContent = estop ? "E-STOP LOCKED" : "E-STOP (Space)";
  }
  const statusTxt = estop ? "LOCKED" : (r.is_moving ? r.active_direction : "Idle");
  panelRobot.innerHTML = `
    <div class="hud-mini-row ${estop ? "is-alert" : ""}">
      <span class="hud-mini-left">
        <span class="status-dot ${estop ? "alert" : (r.is_moving ? "online" : "")}"></span>
        <span>${escapeHtml(r.backend || "simulator")}</span>
      </span>
      <strong>${escapeHtml(statusTxt)}</strong>
    </div>
    <div class="hud-mini-row">
      <span>x: ${Number(pose.x || 0).toFixed(2)}m</span>
      <span>y: ${Number(pose.y || 0).toFixed(2)}m</span>
      <span>${Number(pose.heading_deg || 0).toFixed(0)}°</span>
    </div>`;

  if (state.threeReady && robotGroup && robotBodyMat) {
    robotBodyMat.color.setHex(estop ? PALETTE.red : PALETTE.blue);
    if (robotNoseMat) {
      robotNoseMat.emissive.setHex(estop ? PALETTE.red : PALETTE.blueSoft);
    }
    const trail = Array.isArray(tel.trail) ? tel.trail : [];
    if (robotTrailLine && trail.length >= 2) {
      const pts = trail.map((p) => new THREE.Vector3(Number(p.x || 0), -0.61, -Number(p.y || 0)));
      robotTrailLine.geometry.dispose();
      robotTrailLine.geometry = new THREE.BufferGeometry().setFromPoints(pts);
    }
  }
}

function applyRobotState(robot) {
  if (!robot) return;
  const tel = robot.telemetry || {};
  const pose = tel.pose || { x: 0, y: 0, heading_deg: 0 };
  const startPose = tel.start_pose || pose;
  const durSec = Number(tel.motion_duration_sec || 0);
  state.robot = robot;
  state.robotAnim = {
    startX: Number(startPose.x || 0),
    startY: Number(startPose.y || 0),
    startHeading: Number(startPose.heading_deg || 0),
    targetX: Number(pose.x || 0),
    targetY: Number(pose.y || 0),
    targetHeading: Number(pose.heading_deg || 0),
    startTimeMs: performance.now(),
    durationMs: durSec > 0 ? durSec * 1000 : 0,
  };
  updateRobotUI();
}

async function triggerHudEmergencyStop(source) {
  try {
    const resp = await fetch("/api/robot/emergency-stop", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason: `3D HUD Emergency Stop (${source})`, source }),
    });
    if (resp.ok) {
      const data = await resp.json();
      if (data.state) applyRobotState(data.state);
    }
  } catch (err) {
    console.warn("HUD Emergency Stop failed:", err);
  }
}

function applyDeviceNodeMaterials() {
  for (const [key, node] of deviceNodes.entries()) {
    const info = state.deviceStatusMap[key] || { status: "offline", label: node.slot.label, sub: "Offline" };
    const status = info.status;

    const accentColor =
      status === "online" ? PALETTE.blue : status === "paused" ? PALETTE.amber : PALETTE.graySoft;
    const emissiveColor =
      status === "online" ? PALETTE.blueSoft : status === "paused" ? PALETTE.amber : PALETTE.gray;
    const lineColor =
      status === "online" ? PALETTE.lineOnline : status === "paused" ? PALETTE.linePaused : PALETTE.lineIdle;

    node.glowMats.forEach((mat, idx) => {
      mat.color.setHex(accentColor);
      if ("emissive" in mat && mat.emissive) {
        mat.emissive.setHex(emissiveColor);
        mat.emissiveIntensity = status === "online" ? 0.55 : status === "paused" ? 0.4 : 0.08;
      }
      if (idx > 0 && "opacity" in mat) {
        mat.opacity = status === "offline" ? 0.25 : 0.65;
      }
    });

    node.wireMat.color.setHex(status === "online" ? PALETTE.blueLight : status === "paused" ? PALETTE.amberLight : PALETTE.graySoft);
    node.line.material.color.setHex(lineColor);
    node.line.material.opacity = status === "offline" ? 0.32 : 0.72;

    node.labelEl.className = `node-label ${status}`;
    node.labelEl.innerHTML = `<span class="status-dot ${status}"></span><span>${escapeHtml(node.slot.label)}</span>`;
  }
}

function loadCustomGlb(url) {
  if (!state.threeReady || !GLTFLoader) return;

  // Clear previous custom model cleanly
  while (customModelGroup.children.length > 0) {
    customModelGroup.remove(customModelGroup.children[0]);
  }

  if (!url) {
    customModelGroup.visible = false;
    proceduralCoreGroup.visible = true;
    modelStatus.textContent = "Using procedural central hub.";
    return;
  }

  modelStatus.textContent = "Loading custom .glb prototype…";
  const loader = new GLTFLoader();
  loader.load(
    url,
    (gltf) => {
      const root = gltf.scene || (gltf.scenes && gltf.scenes[0]);
      if (!root) {
        throw new Error("Empty GLB scene");
      }
      // Normalize scale to fit cleanly inside the hub footprint (~2.0 units max)
      const box = new THREE.Box3().setFromObject(root);
      const size = new THREE.Vector3();
      const center = new THREE.Vector3();
      box.getSize(size);
      box.getCenter(center);
      const maxDim = Math.max(size.x, size.y, size.z, 0.001);
      const scale = 2.0 / maxDim;
      root.scale.setScalar(scale);
      root.position.sub(center.multiplyScalar(scale));

      customModelGroup.add(root);
      customModelGroup.visible = true;
      proceduralCoreGroup.visible = false;
      modelStatus.textContent = `Loaded custom model: ${url.split("/").pop()}`;
    },
    undefined,
    (err) => {
      console.warn("Failed to load custom .glb model; keeping procedural hub:", err);
      customModelGroup.visible = false;
      proceduralCoreGroup.visible = true;
      modelStatus.textContent = "Could not load .glb — fell back to procedural shapes.";
    }
  );
}

function projectToScreen(vec3, width, height) {
  tempVec.copy(vec3).project(camera);
  const behind = tempVec.z < -1 || tempVec.z > 1;
  return {
    x: (tempVec.x * 0.5 + 0.5) * width,
    y: (-tempVec.y * 0.5 + 0.5) * height,
    visible: !behind,
  };
}

function updateProjectedOverlays() {
  if (!state.threeReady || state.lowPower) return;
  const width = hudStage.clientWidth || 1;
  const height = hudStage.clientHeight || 1;

  for (const node of deviceNodes.values()) {
    const p = projectToScreen(node.anchorPos, width, height);
    node.labelEl.style.display = p.visible ? "inline-flex" : "none";
    if (p.visible) {
      node.labelEl.style.transform = `translate(-50%, -50%) translate3d(${p.x.toFixed(1)}px, ${p.y.toFixed(1)}px, 0)`;
    }
  }

  for (const item of telemetryOverlays.values()) {
    const p = projectToScreen(item.anchorVec, width, height);
    item.el.style.display = p.visible ? "block" : "none";
    if (p.visible) {
      item.el.style.transform = `translate(-50%, -100%) translate3d(${p.x.toFixed(1)}px, ${p.y.toFixed(1)}px, 0)`;
    }
  }
}

function handleResize() {
  if (!renderer || !camera) return;
  const w = Math.max(hudStage.clientWidth, 1);
  const h = Math.max(hudStage.clientHeight, 1);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  renderer.setSize(w, h, false);
}

function animate(nowMs) {
  if (state.lowPower || !state.threeReady) {
    rafId = null;
    return;
  }
  rafId = requestAnimationFrame(animate);

  const t = nowMs * 0.001;
  const sKey = normalizeStateKey(state.jarvisState);

  // Subtle state-reactive motion for the Central Jarvis Audio Sphere
  if (proceduralCoreGroup && proceduralCoreGroup.visible) {
    let pulse = 1 + Math.sin(t * 1.4) * 0.025;
    let rotSpeed = 0.25;
    let emissiveHex = PALETTE.blue;
    let emissiveInt = 0.14;
    let ringColor = PALETTE.blue;

    if (sKey === "listening") {
      pulse = 1 + Math.sin(t * 3.6) * 0.075;
      rotSpeed = 0.6;
      emissiveHex = PALETTE.sky;
      emissiveInt = 0.34;
      ringColor = PALETTE.sky;
    } else if (sKey === "thinking") {
      pulse = 1 + Math.sin(t * 2.5) * 0.04;
      rotSpeed = 1.25;
      emissiveHex = PALETTE.indigo;
      emissiveInt = 0.3;
      ringColor = PALETTE.indigo;
    } else if (sKey === "speaking") {
      pulse = 1 + Math.sin(t * 6.2) * 0.095 + Math.sin(t * 11.3) * 0.025;
      rotSpeed = 0.85;
      emissiveHex = PALETTE.blue;
      emissiveInt = 0.42;
      ringColor = PALETTE.blue;
    } else if (sKey === "offline") {
      pulse = 1.0;
      rotSpeed = 0.06;
      emissiveHex = PALETTE.gray;
      emissiveInt = 0.04;
      ringColor = PALETTE.graySoft;
    }

    coreSphere.scale.setScalar(pulse);
    coreSphere.material.emissive.setHex(emissiveHex);
    coreSphere.material.emissiveIntensity = emissiveInt;
    coreWire.scale.setScalar(1 + (pulse - 1) * 1.25);
    coreWire.rotation.y = t * rotSpeed * 0.55;
    coreWire.rotation.x = Math.sin(t * 0.4) * 0.18;
    coreRingA.rotation.z = t * rotSpeed;
    coreRingA.material.color.setHex(ringColor);
    coreRingB.rotation.z = -t * rotSpeed * 0.7;
    proceduralCoreGroup.position.y = 0.45 + Math.sin(t * 1.1) * 0.05;
  } else if (customModelGroup && customModelGroup.visible) {
    customModelGroup.rotation.y = t * (sKey === "thinking" ? 0.65 : 0.18);
    customModelGroup.position.y = 0.35 + Math.sin(t * 1.0) * 0.04;
  }

  // Gentle breathing float for online device nodes
  for (const node of deviceNodes.values()) {
    const info = state.deviceStatusMap[node.slot.key];
    const phase = node.slot.pos[0] * 0.7 + node.slot.pos[2] * 0.4;
    const amp = info && info.status === "online" ? 0.05 : 0.015;
    const y = node.slot.pos[1] + Math.sin(t * 1.5 + phase) * amp;
    node.group.position.y = y;
    node.anchorPos.y = y + 0.92;
  }

  // Animate virtual robot rover pose (Milestone 43)
  if (robotGroup && state.robot) {
    const anim = state.robotAnim;
    let frac = 1.0;
    if (anim.durationMs > 0) {
      frac = Math.min(1.0, Math.max(0.0, (performance.now() - anim.startTimeMs) / anim.durationMs));
    }
    const rx = anim.startX + (anim.targetX - anim.startX) * frac;
    const ry = anim.startY + (anim.targetY - anim.startY) * frac;
    let dH = ((anim.targetHeading - anim.startHeading + 540) % 360) - 180;
    const rh = anim.startHeading + dH * frac;
    robotGroup.position.set(rx, -0.56, -ry);
    robotGroup.rotation.y = (rh * Math.PI) / 180;
  }

  controls.update();
  renderer.render(scene, camera);
  updateProjectedOverlays();
}

function startRenderLoop() {
  if (rafId !== null || state.lowPower || !state.threeReady) return;
  rafId = requestAnimationFrame(animate);
}

function stopRenderLoop() {
  if (rafId !== null) {
    cancelAnimationFrame(rafId);
    rafId = null;
  }
}

function setLowPowerMode(enabled, { persist = true } = {}) {
  state.lowPower = Boolean(enabled);
  if (persist) saveLowPower(state.lowPower);

  lowPowerToggle.setAttribute("aria-pressed", state.lowPower ? "true" : "false");
  lowPowerLabel.textContent = state.lowPower ? "2D Only (Active)" : "Low Power / 2D Only";
  hudCanvas.style.display = state.lowPower ? "none" : "block";
  hudOverlayLayer.style.display = state.lowPower ? "none" : "block";
  hud2dView.hidden = !state.lowPower;
  renderModeText.textContent = state.lowPower ? "Low Power · 2D Only" : "3D WebGL";

  if (state.lowPower) {
    stopRenderLoop();
  } else {
    initThreeIfNeeded().then((ok) => {
      if (ok) {
        handleResize();
        startRenderLoop();
      }
    });
  }
}

function resetCameraView() {
  if (!controls || !camera) return;
  camera.position.set(DEFAULT_CAMERA_POS.x, DEFAULT_CAMERA_POS.y, DEFAULT_CAMERA_POS.z);
  controls.target.set(DEFAULT_TARGET.x, DEFAULT_TARGET.y, DEFAULT_TARGET.z);
  controls.update();
}

// ---------------- Data & WebSocket Sync ----------------

async function loadInitialSnapshot() {
  try {
    const resp = await fetch("/api/dashboard/state");
    if (!resp.ok) return;
    const data = await resp.json();
    state.jarvisState = data.state || "Idle";
    state.devices = Array.isArray(data.devices) ? data.devices : [];
    if (Array.isArray(data.telemetry)) {
      data.telemetry.forEach((r) => {
        if (r && r.topic) state.telemetry.set(r.topic, r);
      });
    }
    if (data.robot) applyRobotState(data.robot);
    updateStateUI();
    updateDeviceUI();
    updateTelemetryUI();
  } catch (err) {
    console.warn("Initial dashboard snapshot failed:", err);
  }
}

async function loadAvailableModels() {
  try {
    const resp = await fetch("/api/dashboard/hud3d/models");
    if (!resp.ok) return;
    const data = await resp.json();
    const models = Array.isArray(data.models) ? data.models : [];

    modelSelect.innerHTML = '<option value="">Procedural Hub (Default)</option>';
    models.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m.url;
      opt.textContent = m.filename;
      modelSelect.appendChild(opt);
    });

    if (data.default_model && data.default_model.url) {
      state.customModelUrl = data.default_model.url;
      modelSelect.value = state.customModelUrl;
      if (state.threeReady) {
        loadCustomGlb(state.customModelUrl);
      } else {
        modelStatus.textContent = `Ready: ${data.default_model.filename} (3D mode)`;
      }
    } else {
      modelStatus.textContent = "Drop project.glb into JARVIS_SHARED_DIR/models/";
    }
  } catch {
    // keep default procedural message
  }
}

function connectWebSocket() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws/dashboard`);

  ws.onopen = () => {
    updateWsIndicator(true, "Live WebSocket");
  };

  ws.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data);
      const payload = msg.payload || {};

      if (msg.type === "snapshot") {
        if (payload.state) state.jarvisState = payload.state;
        if (Array.isArray(payload.telemetry)) {
          payload.telemetry.forEach((r) => {
            if (r && r.topic) state.telemetry.set(r.topic, r);
          });
        }
        updateStateUI();
        updateTelemetryUI();
      } else if (msg.type === "status") {
        state.jarvisState = payload.state || "Idle";
        updateStateUI();
      } else if (msg.type === "telemetry") {
        const readings = Array.isArray(payload.readings) ? payload.readings : [];
        readings.forEach((r) => {
          if (r && r.topic) state.telemetry.set(r.topic, r);
        });
        updateTelemetryUI();
      } else if (msg.type === "sensor_alert") {
        const topic = payload.topic;
        if (topic) {
          const prev = state.telemetry.get(topic) || { topic, value_raw: String(payload.value ?? "") };
          state.telemetry.set(topic, {
            ...prev,
            topic,
            value_numeric: typeof payload.value === "number" ? payload.value : prev.value_numeric,
            value_raw: String(payload.value ?? prev.value_raw ?? ""),
            alert_active: true,
            alert_threshold: payload.threshold,
            alert_condition: payload.condition,
            alert_label: `ALERT: ${String(payload.condition || "limit").replace(/_/g, " ")} ${payload.threshold ?? ""}`.trim(),
          });
          updateTelemetryUI();
        }
      } else if (msg.type === "robot_state") {
        applyRobotState(payload);
      } else if (msg.type === "robot_estop") {
        loadInitialSnapshot();
      }
    } catch (err) {
      console.warn("WS parse error:", err);
    }
  };

  ws.onclose = () => {
    updateWsIndicator(false, "Reconnecting…");
    setTimeout(connectWebSocket, 2500);
  };
}

// ---------------- Event Listeners & Boot ----------------

lowPowerToggle.addEventListener("click", () => {
  setLowPowerMode(!state.lowPower, { persist: true });
});

resetViewBtn.addEventListener("click", resetCameraView);

panelToggleBtn.addEventListener("click", () => {
  const collapsed = hudPanel.classList.toggle("collapsed");
  panelToggleBtn.textContent = collapsed ? "Show" : "Hide";
  panelToggleBtn.setAttribute("aria-expanded", collapsed ? "false" : "true");
});

modelSelect.addEventListener("change", () => {
  state.customModelUrl = modelSelect.value;
  if (state.threeReady) {
    loadCustomGlb(state.customModelUrl);
  }
});

if (hudRobotEstopBtn) {
  hudRobotEstopBtn.addEventListener("click", () => triggerHudEmergencyStop("hud3d_button"));
}
if (hudRobotResetBtn) {
  hudRobotResetBtn.addEventListener("click", async () => {
    try {
      const resp = await fetch("/api/robot/reset", { method: "POST" });
      if (resp.ok) {
        const data = await resp.json();
        if (data.state) applyRobotState(data.state);
      }
    } catch (err) {
      console.warn("HUD robot reset failed:", err);
    }
  });
}

document.addEventListener("keydown", (event) => {
  if (event.code !== "Space" && event.key !== " ") return;
  const tag = (event.target && event.target.tagName ? event.target.tagName.toUpperCase() : "");
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (event.target && event.target.isContentEditable)) {
    return;
  }
  event.preventDefault();
  triggerHudEmergencyStop("hud3d_spacebar");
});

// Boot sequence
updateStateUI();
updateDeviceUI();
updateTelemetryUI();
setLowPowerMode(state.lowPower, { persist: false });
loadInitialSnapshot();
loadAvailableModels();
connectWebSocket();

// Gentle periodic device refresh so online/offline/paused transitions stay accurate
setInterval(async () => {
  try {
    const resp = await fetch("/api/dashboard/state");
    if (!resp.ok) return;
    const data = await resp.json();
    if (Array.isArray(data.devices)) {
      state.devices = data.devices;
      updateDeviceUI();
    }
  } catch {
    // ignore transient poll errors
  }
}, 5000);
