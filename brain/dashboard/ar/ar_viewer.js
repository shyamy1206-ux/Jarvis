import * as THREE from "three";
import { ARButton } from "three/addons/webxr/ARButton.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

// ---------------------------------------------------------------------------
// Strict client-side allowlist matching brain/ar_hologram.py (zero eval!)
// ---------------------------------------------------------------------------
const ALLOWED_THREE_CLASSES = new Set([
  "BoxGeometry",
  "SphereGeometry",
  "CylinderGeometry",
  "ConeGeometry",
  "TorusGeometry",
  "TorusKnotGeometry",
  "PlaneGeometry",
  "RingGeometry",
  "CircleGeometry",
  "DodecahedronGeometry",
  "OctahedronGeometry",
  "IcosahedronGeometry",
  "TetrahedronGeometry",
  "CapsuleGeometry",
  "EdgesGeometry",
  "MeshStandardMaterial",
  "MeshPhysicalMaterial",
  "MeshPhongMaterial",
  "MeshLambertMaterial",
  "MeshBasicMaterial",
  "LineBasicMaterial",
  "PointsMaterial",
  "Group",
  "Mesh",
  "LineSegments",
  "Points",
  "GridHelper",
  "AmbientLight",
  "DirectionalLight",
  "HemisphereLight",
  "PointLight",
  "SpotLight",
  "Color",
  "Vector3",
  "Euler",
]);

const ALLOWED_THREE_CONSTANTS = new Set([
  "DoubleSide",
  "FrontSide",
  "BackSide",
  "AdditiveBlending",
  "NormalBlending",
]);

const ALLOWED_MATH = new Set([
  "PI",
  "E",
  "sin",
  "cos",
  "tan",
  "sqrt",
  "abs",
  "min",
  "max",
  "floor",
  "ceil",
  "round",
  "pow",
]);

const ALLOWED_PROPS = new Set([
  "position",
  "rotation",
  "scale",
  "name",
  "userData",
  "layer",
  "label",
  "dimension",
  "sensor",
  "visible",
  "castShadow",
  "receiveShadow",
  "material",
  "geometry",
  "color",
  "emissive",
  "emissiveIntensity",
  "metalness",
  "roughness",
  "opacity",
  "transparent",
  "wireframe",
  "side",
  "blending",
  "intensity",
  "distance",
  "decay",
  "size",
  "x",
  "y",
  "z",
  "text",
  "detail",
  "kind",
  "partName",
  "add",
  "set",
  "setScalar",
  "push",
  "rotateX",
  "rotateY",
  "rotateZ",
  "lookAt",
]);

const ALLOWED_METHODS = new Set([
  "add",
  "set",
  "setScalar",
  "push",
  "rotateX",
  "rotateY",
  "rotateZ",
  "lookAt",
]);

// Safe recursive-descent tokenizer + evaluator for the declarative Three-Live subset.
// Never uses eval(), new Function(), DOM APIs, or network calls.
function tokenizeDeclarativeScript(source) {
  const tokens = [];
  const re =
    /\/\/[^\n]*|\/\*[\s\S]*?\*\/|'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|0[xX][0-9a-fA-F]+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|[A-Za-z_][A-Za-z0-9_]*|[=+\-*/.,:;(){}\[\]]|\s+/g;
  let lastIndex = 0;
  let match;
  while ((match = re.exec(source)) !== null) {
    if (match.index !== lastIndex) {
      throw new Error(`Unexpected character in scene script at index ${lastIndex}`);
    }
    lastIndex = re.lastIndex;
    const raw = match[0];
    if (/^\s+$/.test(raw) || raw.startsWith("//") || raw.startsWith("/*")) {
      continue;
    }
    if (raw.startsWith("'") || raw.startsWith('"')) {
      const inner = raw.slice(1, -1).replace(/\\(['"\\nrt])/g, (_, ch) => {
        if (ch === "n") return "\n";
        if (ch === "r") return "\r";
        if (ch === "t") return "\t";
        return ch;
      });
      tokens.push({ type: "STRING", value: inner });
    } else if (/^0[xX]/.test(raw)) {
      tokens.push({ type: "NUMBER", value: parseInt(raw, 16) });
    } else if (/^\d/.test(raw)) {
      tokens.push({ type: "NUMBER", value: Number(raw) });
    } else if (/^[A-Za-z_]/.test(raw)) {
      tokens.push({ type: "IDENT", value: raw });
    } else {
      tokens.push({ type: "OP", value: raw });
    }
  }
  if (lastIndex !== source.length) {
    throw new Error("Trailing invalid characters in scene script");
  }
  return tokens;
}

function executeSafeThreeLiveScript(code, rootGroup, labelsOut) {
  const tokens = tokenizeDeclarativeScript(String(code || ""));
  let pos = 0;
  const env = new Map([
    ["THREE", THREE],
    ["Math", Math],
    ["root", rootGroup],
    ["hologram", rootGroup],
    ["scene", rootGroup],
    ["labels", labelsOut],
    ["true", true],
    ["false", false],
    ["null", null],
  ]);

  const peek = () => tokens[pos] || null;
  const next = () => tokens[pos++] || null;
  const expectOp = (op) => {
    const t = next();
    if (!t || t.type !== "OP" || t.value !== op) {
      throw new Error(`Expected '${op}' in scene script`);
    }
    return t;
  };
  const matchOp = (op) => {
    const t = peek();
    if (t && t.type === "OP" && t.value === op) {
      pos += 1;
      return true;
    }
    return false;
  };

  function resolveMember(obj, prop, isThreeRoot, isMathRoot) {
    if (isThreeRoot) {
      if (!ALLOWED_THREE_CLASSES.has(prop) && !ALLOWED_THREE_CONSTANTS.has(prop)) {
        throw new Error(`Disallowed THREE member: ${prop}`);
      }
      return obj[prop];
    }
    if (isMathRoot) {
      if (!ALLOWED_MATH.has(prop)) {
        throw new Error(`Disallowed Math member: ${prop}`);
      }
      return obj[prop];
    }
    if (!ALLOWED_PROPS.has(prop)) {
      throw new Error(`Disallowed property: ${prop}`);
    }
    return obj[prop];
  }

  function parsePrimary() {
    const t = peek();
    if (!t) throw new Error("Unexpected end of scene script");

    if (t.type === "NUMBER" || t.type === "STRING") {
      pos += 1;
      return t.value;
    }
    if (t.type === "OP" && t.value === "(") {
      pos += 1;
      const val = parseExpression();
      expectOp(")");
      return val;
    }
    if (t.type === "OP" && t.value === "[") {
      pos += 1;
      const arr = [];
      if (!matchOp("]")) {
        do {
          if (peek() && peek().type === "OP" && peek().value === "]") break;
          arr.push(parseExpression());
        } while (matchOp(","));
        expectOp("]");
      }
      return arr;
    }
    if (t.type === "OP" && t.value === "{") {
      pos += 1;
      const obj = {};
      if (!matchOp("}")) {
        do {
          if (peek() && peek().type === "OP" && peek().value === "}") break;
          const keyTok = next();
          if (!keyTok || (keyTok.type !== "IDENT" && keyTok.type !== "STRING")) {
            throw new Error("Expected object key in scene script");
          }
          if (!ALLOWED_PROPS.has(String(keyTok.value))) {
            throw new Error(`Disallowed object key: ${keyTok.value}`);
          }
          expectOp(":");
          obj[String(keyTok.value)] = parseExpression();
        } while (matchOp(","));
        expectOp("}");
      }
      return obj;
    }
    if (t.type === "IDENT" && t.value === "new") {
      pos += 1;
      const rootTok = next();
      if (!rootTok || rootTok.type !== "IDENT" || rootTok.value !== "THREE") {
        throw new Error("Only 'new THREE.<Class>(...)' is allowed");
      }
      expectOp(".");
      const clsTok = next();
      if (!clsTok || clsTok.type !== "IDENT" || !ALLOWED_THREE_CLASSES.has(clsTok.value)) {
        throw new Error(`Class THREE.${clsTok ? clsTok.value : "?"} not allowed`);
      }
      const Ctor = THREE[clsTok.value];
      const args = parseArgList();
      return new Ctor(...args);
    }
    if (t.type === "IDENT") {
      pos += 1;
      if (!env.has(t.value)) {
        throw new Error(`Unknown identifier: ${t.value}`);
      }
      return env.get(t.value);
    }
    throw new Error(`Unexpected token in expression: ${t.value}`);
  }

  function parseArgList() {
    expectOp("(");
    const args = [];
    if (!matchOp(")")) {
      do {
        if (peek() && peek().type === "OP" && peek().value === ")") break;
        args.push(parseExpression());
      } while (matchOp(","));
      expectOp(")");
    }
    return args;
  }

  function parsePostfix() {
    let val = parsePrimary();
    let isThreeRoot = val === THREE;
    let isMathRoot = val === Math;
    let parentObj = null;
    let memberName = null;

    while (true) {
      if (matchOp(".")) {
        const propTok = next();
        if (!propTok || propTok.type !== "IDENT") {
          throw new Error("Expected property name after '.'");
        }
        parentObj = val;
        memberName = propTok.value;
        const nextVal = resolveMember(parentObj, memberName, isThreeRoot, isMathRoot);
        isThreeRoot = false;
        isMathRoot = false;
        if (peek() && peek().type === "OP" && peek().value === "(") {
          if (parentObj === Math) {
            if (!ALLOWED_MATH.has(memberName) || typeof nextVal !== "function") {
              throw new Error(`Disallowed Math call: ${memberName}`);
            }
            const args = parseArgList();
            val = nextVal.apply(Math, args);
          } else if (ALLOWED_METHODS.has(memberName) && typeof nextVal === "function") {
            const args = parseArgList();
            val = nextVal.apply(parentObj, args);
          } else {
            throw new Error(`Disallowed method call: ${memberName}`);
          }
          parentObj = null;
          memberName = null;
        } else {
          val = nextVal;
        }
      } else {
        break;
      }
    }
    return val;
  }

  function parseUnary() {
    if (matchOp("-")) return -parseUnary();
    if (matchOp("+")) return +parseUnary();
    return parsePostfix();
  }

  function parseMulDiv() {
    let left = parseUnary();
    while (peek() && peek().type === "OP" && (peek().value === "*" || peek().value === "/")) {
      const op = next().value;
      const right = parseUnary();
      left = op === "*" ? left * right : left / right;
    }
    return left;
  }

  function parseExpression() {
    let left = parseMulDiv();
    while (peek() && peek().type === "OP" && (peek().value === "+" || peek().value === "-")) {
      const op = next().value;
      const right = parseMulDiv();
      left = op === "+" ? left + right : left - right;
    }
    return left;
  }

  function parseStatement() {
    const t = peek();
    if (!t) return;
    if (matchOp(";")) return;

    if (t.type === "IDENT" && (t.value === "const" || t.value === "let")) {
      pos += 1;
      const varTok = next();
      if (!varTok || varTok.type !== "IDENT") {
        throw new Error("Expected variable name after const/let");
      }
      if (env.has(varTok.value) && ["THREE", "Math", "root", "hologram", "scene", "labels"].includes(varTok.value)) {
        throw new Error(`Cannot shadow reserved variable ${varTok.value}`);
      }
      expectOp("=");
      const value = parseExpression();
      env.set(varTok.value, value);
      matchOp(";");
      return;
    }

    // Check for assignment target: `ident(.prop)+ = expr`
    const savedPos = pos;
    if (t.type === "IDENT" && env.has(t.value)) {
      let target = env.get(t.value);
      pos += 1;
      let prop = null;
      let isAssign = false;
      while (matchOp(".")) {
        const propTok = next();
        if (!propTok || propTok.type !== "IDENT" || !ALLOWED_PROPS.has(propTok.value)) {
          break;
        }
        if (matchOp("=")) {
          prop = propTok.value;
          isAssign = true;
          break;
        }
        target = target[propTok.value];
      }
      if (isAssign && target && prop) {
        target[prop] = parseExpression();
        matchOp(";");
        return;
      }
      pos = savedPos;
    }

    parseExpression();
    matchOp(";");
  }

  while (pos < tokens.length) {
    parseStatement();
  }
}

// ---------------------------------------------------------------------------
// Viewer state & Three.js scene setup
// ---------------------------------------------------------------------------
const canvasWrap = document.getElementById("ar-canvas-wrap");
const labelsLayer = document.getElementById("labels-layer");
const statusHint = document.getElementById("statusHint");
const modePill = document.getElementById("modePill");
const wsPill = document.getElementById("wsPill");
const wsText = document.getElementById("wsText");
const activeModelLabel = document.getElementById("activeModelLabel");
const arButtonSlot = document.getElementById("ar-button-slot");
const offlineNote = document.getElementById("offlineNote");
const btnWireframe = document.getElementById("btnWireframe");
const btnRotate = document.getElementById("btnRotate");
const btnLabels = document.getElementById("btnLabels");
const micBtn = document.getElementById("micBtn");
const arCmdForm = document.getElementById("arCmdForm");
const arCmdInput = document.getElementById("arCmdInput");

const scene = new THREE.Scene();

const camera = new THREE.PerspectiveCamera(58, window.innerWidth / window.innerHeight, 0.01, 30);
camera.position.set(0.36, 0.30, 0.44);

const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.xr.enabled = true;
renderer.outputColorSpace = THREE.SRGBColorSpace;
canvasWrap.appendChild(renderer.domElement);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.08;
controls.target.set(0, 0.12, 0);
controls.minDistance = 0.14;
controls.maxDistance = 2.5;
controls.update();

// Clean studio lighting (works cleanly in both AR passthrough and desktop fallback)
const hemiLight = new THREE.HemisphereLight(0xffffff, 0x93c5fd, 1.15);
scene.add(hemiLight);

const keyLight = new THREE.DirectionalLight(0xffffff, 1.25);
keyLight.position.set(1.2, 2.0, 1.5);
scene.add(keyLight);

const rimLight = new THREE.DirectionalLight(0x60a5fa, 0.75);
rimLight.position.set(-1.4, 0.9, -1.2);
scene.add(rimLight);

// Subtle grid floor shown only in desktop/fallback preview
const desktopGrid = new THREE.GridHelper(1.2, 16, 0x3b82f6, 0xbfdbfe);
desktopGrid.position.y = 0;
scene.add(desktopGrid);

// Hologram anchor & inner rotatable group
const hologramAnchor = new THREE.Group();
scene.add(hologramAnchor);

const hologramRoot = new THREE.Group();
hologramAnchor.add(hologramRoot);

// Glowing blue-and-white desk placement reticle for WebXR hit-test
const reticle = new THREE.Mesh(
  new THREE.RingGeometry(0.065, 0.082, 40).rotateX(-Math.PI / 2),
  new THREE.MeshBasicMaterial({ color: 0x2563eb, side: THREE.DoubleSide, transparent: true, opacity: 0.9 })
);
reticle.matrixAutoUpdate = false;
reticle.visible = false;
scene.add(reticle);

const reticleInner = new THREE.Mesh(
  new THREE.CircleGeometry(0.015, 24).rotateX(-Math.PI / 2),
  new THREE.MeshBasicMaterial({ color: 0xffffff, side: THREE.DoubleSide, transparent: true, opacity: 0.9 })
);
reticle.add(reticleInner);

// State variables
let autoRotate = true;
let wireframeEnabled = false;
let labelsVisible = true;
let highlightedTarget = null;
let targetScale = 1.0;
let userPlacedInAR = false;
let inARSession = false;
let hitTestSource = null;
let hitTestSourceRequested = false;

let activeLabels = []; // [{ text, detail, position: [x,y,z], partName, el }]
let originalMaterials = new Map(); // mesh.uuid -> { colorHex, emissiveHex, emissiveIntensity, opacity, wireframe }
let ws = null;
let gltfLoader = new GLTFLoader();
const sensorValues = new Map();

// ---------------------------------------------------------------------------
// Floating 3D-projected HTML labels (XSS-safe textContent only)
// ---------------------------------------------------------------------------
function rebuildLabelElements() {
  labelsLayer.innerHTML = "";
  for (const item of activeLabels) {
    const el = document.createElement("div");
    el.className = "holo-label";
    const title = document.createElement("div");
    title.className = "holo-label-title";
    title.textContent = String(item.text || "Part");
    el.appendChild(title);

    if (item.detail) {
      const detail = document.createElement("div");
      detail.className = "holo-label-detail";
      detail.textContent = String(item.detail);
      el.appendChild(detail);
    }

    if (
      highlightedTarget &&
      item.partName &&
      item.partName.toLowerCase().includes(highlightedTarget.toLowerCase())
    ) {
      el.classList.add("highlighted");
    }
    labelsLayer.appendChild(el);
    item.el = el;
  }
}

function updateLabelPositions() {
  if (!labelsVisible || activeLabels.length === 0) {
    labelsLayer.style.opacity = "0";
    return;
  }
  labelsLayer.style.opacity = "1";

  const width = window.innerWidth;
  const height = window.innerHeight;
  const worldVec = new THREE.Vector3();

  for (const item of activeLabels) {
    if (!item.el) continue;
    const posArr = Array.isArray(item.position) ? item.position : [0, 0.2, 0];
    worldVec.set(Number(posArr[0]) || 0, Number(posArr[1]) || 0.2, Number(posArr[2]) || 0);
    hologramRoot.localToWorld(worldVec);
    worldVec.project(camera);

    const visible = worldVec.z >= -1 && worldVec.z <= 1;
    if (!visible) {
      item.el.style.opacity = "0";
      continue;
    }
    const sx = (worldVec.x * 0.5 + 0.5) * width;
    const sy = (-worldVec.y * 0.5 + 0.5) * height;
    item.el.style.left = `${sx}px`;
    item.el.style.top = `${sy}px`;
    item.el.style.opacity = "1";
  }
}

function appendBoundingBoxDimensionLabel(labelPrefix) {
  const box = new THREE.Box3().setFromObject(hologramRoot);
  if (box.isEmpty()) return;
  const size = new THREE.Vector3();
  box.getSize(size);
  const wCm = (size.x * 100).toFixed(1);
  const hCm = (size.y * 100).toFixed(1);
  const dCm = (size.z * 100).toFixed(1);
  const hasDim = activeLabels.some((l) => String(l.detail || "").includes("cm"));
  if (!hasDim) {
    activeLabels.push({
      text: labelPrefix || "Dimensions",
      detail: `${wCm} x ${dCm} x ${hCm} cm`,
      position: [0, Math.max(0.18, box.max.y + 0.04), 0],
      partName: "top_layer",
    });
  }
}

// ---------------------------------------------------------------------------
// Hologram material snapshots, wireframe, and layer highlight
// ---------------------------------------------------------------------------
function clearHologramGroup() {
  while (hologramRoot.children.length > 0) {
    const child = hologramRoot.children[0];
    hologramRoot.remove(child);
    child.traverse((node) => {
      if (node.geometry && typeof node.geometry.dispose === "function") {
        node.geometry.dispose();
      }
      if (node.material) {
        const mats = Array.isArray(node.material) ? node.material : [node.material];
        mats.forEach((m) => m && typeof m.dispose === "function" && m.dispose());
      }
    });
  }
  originalMaterials.clear();
  activeLabels = [];
  highlightedTarget = null;
  rebuildLabelElements();
}

function snapshotMaterials() {
  originalMaterials.clear();
  hologramRoot.traverse((node) => {
    if (node.isMesh && node.material && !Array.isArray(node.material)) {
      const m = node.material;
      originalMaterials.set(node.uuid, {
        colorHex: m.color ? m.color.getHex() : 0x3b82f6,
        emissiveHex: m.emissive ? m.emissive.getHex() : 0x000000,
        emissiveIntensity: typeof m.emissiveIntensity === "number" ? m.emissiveIntensity : 0,
        opacity: typeof m.opacity === "number" ? m.opacity : 1,
        transparent: Boolean(m.transparent),
        wireframe: Boolean(m.wireframe),
      });
    }
  });
}

function applyMaterialModes() {
  hologramRoot.traverse((node) => {
    if (!node.isMesh || !node.material || Array.isArray(node.material)) return;
    const orig = originalMaterials.get(node.uuid);
    const m = node.material;
    m.wireframe = wireframeEnabled;
    if (!orig) return;

    const name = String(node.name || "").toLowerCase();
    if (!highlightedTarget) {
      if (m.color) m.color.setHex(orig.colorHex);
      if (m.emissive) m.emissive.setHex(orig.emissiveHex);
      if ("emissiveIntensity" in m) m.emissiveIntensity = orig.emissiveIntensity;
      m.opacity = orig.opacity;
      m.transparent = orig.transparent;
    } else if (name && name.includes(highlightedTarget.toLowerCase())) {
      if (m.color) m.color.setHex(0xffffff);
      if (m.emissive) m.emissive.setHex(0x2563eb);
      if ("emissiveIntensity" in m) m.emissiveIntensity = 0.85;
      m.opacity = 1.0;
      m.transparent = false;
    } else {
      if (m.color) m.color.setHex(orig.colorHex);
      if (m.emissive) m.emissive.setHex(0x000000);
      if ("emissiveIntensity" in m) m.emissiveIntensity = 0.05;
      m.opacity = Math.min(orig.opacity, 0.35);
      m.transparent = true;
    }
    m.needsUpdate = true;
  });

  btnWireframe.classList.toggle("active", wireframeEnabled);
  btnWireframe.dataset.cmd = wireframeEnabled ? "solid mode" : "make it wireframe";
  rebuildLabelElements();
}

function loadDefaultHologram() {
  const defaultScript = `
    const baseMat = new THREE.MeshStandardMaterial({ color: 0x1d4ed8, metalness: 0.35, roughness: 0.3, transparent: true, opacity: 0.85 });
    const coreMat = new THREE.MeshStandardMaterial({ color: 0x3b82f6, metalness: 0.25, roughness: 0.25, emissive: 0x1d4ed8, emissiveIntensity: 0.35, transparent: true, opacity: 0.88 });
    const topMat = new THREE.MeshStandardMaterial({ color: 0xe0f2fe, metalness: 0.2, roughness: 0.2, emissive: 0x3b82f6, emissiveIntensity: 0.28, transparent: true, opacity: 0.94 });
    const edgeMat = new THREE.LineBasicMaterial({ color: 0x93c5fd, transparent: true, opacity: 0.92 });
    const baseGeo = new THREE.BoxGeometry(0.28, 0.032, 0.20);
    const baseMesh = new THREE.Mesh(baseGeo, baseMat);
    baseMesh.name = 'base_layer';
    baseMesh.position.set(0, 0.016, 0);
    root.add(baseMesh);
    const baseEdges = new THREE.LineSegments(new THREE.EdgesGeometry(baseGeo), edgeMat);
    baseEdges.position.set(0, 0.016, 0);
    root.add(baseEdges);
    const coreGeo = new THREE.BoxGeometry(0.22, 0.048, 0.16);
    const coreMesh = new THREE.Mesh(coreGeo, coreMat);
    coreMesh.name = 'core_layer';
    coreMesh.position.set(0, 0.082, 0);
    root.add(coreMesh);
    const topGeo = new THREE.BoxGeometry(0.16, 0.036, 0.11);
    const topMesh = new THREE.Mesh(topGeo, topMat);
    topMesh.name = 'top_layer';
    topMesh.position.set(0, 0.148, 0);
    root.add(topMesh);
    const topEdges = new THREE.LineSegments(new THREE.EdgesGeometry(topGeo), edgeMat);
    topEdges.position.set(0, 0.148, 0);
    root.add(topEdges);
    const beacon = new THREE.Mesh(new THREE.OctahedronGeometry(0.022, 0), topMat);
    beacon.name = 'top_layer';
    beacon.position.set(0, 0.205, 0);
    root.add(beacon);
    labels.push({ text: 'JARVIS Core', detail: '28 x 20 x 22 cm', position: [0, 0.245, 0], partName: 'top_layer' });
    labels.push({ text: 'Base Layer', detail: '28 x 20 cm', position: [-0.15, 0.03, 0.10], partName: 'base_layer' });
    labels.push({ text: 'Top Layer', detail: '16 x 11 cm', position: [0.13, 0.155, 0.06], partName: 'top_layer' });
  `;
  loadHologramPayload({
    mode: "scene_script",
    description: "JARVIS Core Hologram",
    scene_script: defaultScript,
    labels: [],
  });
}

function loadHologramPayload(payload) {
  if (!payload || typeof payload !== "object") return;
  clearHologramGroup();
  targetScale = 1.0;
  hologramRoot.scale.setScalar(1.0);
  hologramRoot.rotation.set(0, 0, 0);

  const labelTitle = String(payload.description || payload.model_filename || "JARVIS Hologram");
  activeModelLabel.textContent = labelTitle;

  if (payload.mode === "glb" && payload.model_url) {
    const modelUrl = String(payload.model_url);
    if (!modelUrl.startsWith("/api/ar/models/")) {
      statusHint.textContent = "Blocked non-local GLB URL.";
      return;
    }
    statusHint.textContent = `Loading ${payload.model_filename || "GLB model"}...`;
    gltfLoader.load(
      modelUrl,
      (gltf) => {
        const obj = gltf.scene;
        obj.name = "model_root";
        // Auto-normalize scale to comfortable desk size (~0.30 m max dimension)
        const box = new THREE.Box3().setFromObject(obj);
        const size = new THREE.Vector3();
        box.getSize(size);
        const maxDim = Math.max(size.x, size.y, size.z, 0.001);
        const norm = 0.30 / maxDim;
        obj.scale.setScalar(norm);
        const scaledBox = new THREE.Box3().setFromObject(obj);
        obj.position.y -= scaledBox.min.y;
        hologramRoot.add(obj);
        snapshotMaterials();
        activeLabels = Array.isArray(payload.labels) ? [...payload.labels] : [];
        appendBoundingBoxDimensionLabel(labelTitle);
        applyMaterialModes();
        statusHint.textContent = inARSession
          ? "Tap detected desk surface to place hologram"
          : "Drag to rotate · Pinch/Scroll to scale";
      },
      undefined,
      (err) => {
        statusHint.textContent = "Could not load GLB model.";
        console.error("GLB load error:", err);
      }
    );
    return;
  }

  if (payload.mode === "scene_script" && payload.scene_script) {
    const collectedLabels = [];
    try {
      executeSafeThreeLiveScript(payload.scene_script, hologramRoot, collectedLabels);
      snapshotMaterials();
      activeLabels = collectedLabels.length > 0 ? collectedLabels : Array.isArray(payload.labels) ? [...payload.labels] : [];
      appendBoundingBoxDimensionLabel(labelTitle);
      applyMaterialModes();
      statusHint.textContent = inARSession
        ? "Tap detected desk surface to place hologram"
        : `Projected: ${labelTitle}`;
    } catch (err) {
      statusHint.textContent = `Scene rejected safely: ${err.message}`;
      console.error("Declarative AR scene error:", err);
    }
  }
}

// ---------------------------------------------------------------------------
// Voice / WebSocket AR command executor
// ---------------------------------------------------------------------------
function applyARCommand(cmd) {
  if (!cmd || !cmd.action) return;
  switch (cmd.action) {
    case "zoom_in":
      targetScale = Math.min(3.5, targetScale * (Number(cmd.factor) || 1.25));
      statusHint.textContent = `Scale: ${(targetScale * 100).toFixed(0)}%`;
      break;
    case "zoom_out":
      targetScale = Math.max(0.25, targetScale * (Number(cmd.factor) || 0.8));
      statusHint.textContent = `Scale: ${(targetScale * 100).toFixed(0)}%`;
      break;
    case "wireframe_on":
      wireframeEnabled = true;
      applyMaterialModes();
      statusHint.textContent = "Wireframe mode ON";
      break;
    case "wireframe_off":
      wireframeEnabled = false;
      applyMaterialModes();
      statusHint.textContent = "Solid mode ON";
      break;
    case "highlight_layer":
      highlightedTarget = String(cmd.target || "top_layer");
      applyMaterialModes();
      statusHint.textContent = `Highlighted: ${highlightedTarget.replace(/_/g, " ")}`;
      break;
    case "clear_highlight":
      highlightedTarget = null;
      applyMaterialModes();
      statusHint.textContent = "Highlight cleared";
      break;
    case "set_rotate":
      autoRotate = Boolean(cmd.enabled);
      btnRotate.classList.toggle("active", autoRotate);
      btnRotate.dataset.cmd = autoRotate ? "pause rotation" : "start rotation";
      statusHint.textContent = autoRotate ? "Auto-rotate ON" : "Rotation paused";
      break;
    case "rotate_step":
      hologramRoot.rotation.y += Number(cmd.delta_rad) || 0.5236;
      break;
    case "set_labels":
      labelsVisible = Boolean(cmd.visible);
      btnLabels.classList.toggle("active", labelsVisible);
      btnLabels.dataset.cmd = labelsVisible ? "hide labels" : "show labels";
      statusHint.textContent = labelsVisible ? "Labels visible" : "Labels hidden";
      break;
    case "reset":
      targetScale = 1.0;
      wireframeEnabled = false;
      highlightedTarget = null;
      autoRotate = true;
      labelsVisible = true;
      hologramRoot.rotation.set(0, 0, 0);
      btnRotate.classList.add("active");
      btnLabels.classList.add("active");
      applyMaterialModes();
      statusHint.textContent = "View reset";
      break;
    default:
      break;
  }
}

function sendVoiceCommand(text) {
  const cleaned = String(text || "").trim();
  if (!cleaned) return;
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ type: "ar_command", text: cleaned }));
  } else {
    fetch("/api/ar/command", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: cleaned }),
    })
      .then((r) => r.json())
      .then((cmd) => applyARCommand(cmd))
      .catch((err) => console.error("AR command error:", err));
  }
}

// ---------------------------------------------------------------------------
// Native WebXR AR setup (Android Chrome) + clean desktop fallback
// ---------------------------------------------------------------------------
async function setupWebXR() {
  if ("xr" in navigator && typeof navigator.xr.isSessionSupported === "function") {
    try {
      const supported = await navigator.xr.isSessionSupported("immersive-ar");
      if (supported) {
        const arBtn = ARButton.createButton(renderer, {
          requiredFeatures: ["hit-test"],
          optionalFeatures: ["dom-overlay"],
          domOverlay: { root: document.getElementById("ar-overlay") },
        });
        arButtonSlot.appendChild(arBtn);
        modePill.textContent = "WebXR AR Ready";
        return;
      }
    } catch (err) {
      console.warn("WebXR probe failed:", err);
    }
  }
  modePill.textContent = "3D Preview";
  offlineNote.style.display = "block";
  offlineNote.textContent = "Desktop/non-AR preview active. Open this page in Android Chrome for desk-surface WebXR AR.";
}

const controller = renderer.xr.getController(0);
controller.addEventListener("select", () => {
  if (reticle.visible) {
    hologramAnchor.position.setFromMatrixPosition(reticle.matrix);
    hologramAnchor.visible = true;
    userPlacedInAR = true;
    statusHint.textContent = "Placed! Drag to rotate · Pinch to scale";
  }
});
scene.add(controller);

renderer.xr.addEventListener("sessionstart", () => {
  inARSession = true;
  userPlacedInAR = false;
  desktopGrid.visible = false;
  controls.enabled = false;
  hologramAnchor.visible = false;
  modePill.textContent = "AR Live";
  statusHint.textContent = "Point at your desk to detect a surface...";
});

renderer.xr.addEventListener("sessionend", () => {
  inARSession = false;
  hitTestSourceRequested = false;
  hitTestSource = null;
  reticle.visible = false;
  desktopGrid.visible = true;
  controls.enabled = true;
  hologramAnchor.position.set(0, 0, 0);
  hologramAnchor.visible = true;
  modePill.textContent = "WebXR AR Ready";
  statusHint.textContent = "Drag to rotate · Pinch/Scroll to scale";
});

// Touch gestures: 1-finger drag to rotate, 2-finger pinch to scale
let lastPinchDist = null;
let lastTouchX = null;

renderer.domElement.addEventListener(
  "touchstart",
  (e) => {
    if (e.touches.length === 2) {
      const dx = e.touches[0].clientX - e.touches[1].clientX;
      const dy = e.touches[0].clientY - e.touches[1].clientY;
      lastPinchDist = Math.hypot(dx, dy);
    } else if (e.touches.length === 1) {
      lastTouchX = e.touches[0].clientX;
    }
  },
  { passive: true }
);

renderer.domElement.addEventListener(
  "touchmove",
  (e) => {
    if (e.touches.length === 2 && lastPinchDist) {
      const dx = e.touches[0].clientX - e.touches[1].clientX;
      const dy = e.touches[0].clientY - e.touches[1].clientY;
      const dist = Math.hypot(dx, dy);
      if (lastPinchDist > 5) {
        targetScale = Math.min(3.5, Math.max(0.25, targetScale * (dist / lastPinchDist)));
      }
      lastPinchDist = dist;
    } else if (inARSession && e.touches.length === 1 && lastTouchX !== null) {
      const dx = e.touches[0].clientX - lastTouchX;
      hologramRoot.rotation.y += dx * 0.012;
      lastTouchX = e.touches[0].clientX;
    }
  },
  { passive: true }
);

renderer.domElement.addEventListener(
  "touchend",
  () => {
    lastPinchDist = null;
    lastTouchX = null;
  },
  { passive: true }
);

// ---------------------------------------------------------------------------
// Live WebSocket stream (/ws/dashboard) + initial REST hydration
// ---------------------------------------------------------------------------
function updateSensorLabel(topic, value) {
  const shortName = String(topic || "sensor").split("/").pop().replace(/_/g, " ");
  sensorValues.set(shortName, value);
  const existing = activeLabels.find((l) => String(l.text || "").toLowerCase() === shortName.toLowerCase());
  if (existing) {
    existing.detail = String(value);
    rebuildLabelElements();
  }
}

async function hydrateInitialState() {
  try {
    const resp = await fetch("/api/ar/state");
    if (!resp.ok) return;
    const data = await resp.json();
    if (data.active_hologram) {
      loadHologramPayload(data.active_hologram);
    } else {
      loadDefaultHologram();
    }
    const readings = data.sensors && data.sensors.readings ? data.sensors.readings : [];
    for (const r of readings.slice(0, 2)) {
      updateSensorLabel(r.topic, `${r.value}${r.unit ? " " + r.unit : ""}`);
    }
  } catch (err) {
    console.warn("Initial AR state fetch failed:", err);
    loadDefaultHologram();
  }
}

function connectWebSocket() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws/dashboard`);

  ws.onopen = () => {
    wsPill.classList.add("live");
    wsText.textContent = "Live";
  };

  ws.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data);
      if (msg.type === "ar_hologram") {
        loadHologramPayload(msg.payload);
      } else if (msg.type === "ar_command") {
        applyARCommand(msg.payload);
      } else if (msg.type === "sensor_alert" && msg.payload) {
        updateSensorLabel(msg.payload.topic, msg.payload.value);
      }
    } catch (err) {
      console.error("AR WS message error:", err);
    }
  };

  ws.onclose = () => {
    wsPill.classList.remove("live");
    wsText.textContent = "Reconnecting";
    setTimeout(connectWebSocket, 2500);
  };
}

// ---------------------------------------------------------------------------
// Optional Browser SpeechRecognition voice command button
// ---------------------------------------------------------------------------
const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
let recognition = null;
let micActive = false;

if (SpeechRec) {
  recognition = new SpeechRec();
  recognition.lang = "en-US";
  recognition.interimResults = false;
  recognition.continuous = true;

  recognition.onresult = (event) => {
    const res = event.results[event.results.length - 1];
    if (res && res[0] && res[0].transcript) {
      const spoken = res[0].transcript.trim();
      arCmdInput.value = spoken;
      sendVoiceCommand(spoken);
    }
  };

  recognition.onend = () => {
    micActive = false;
    micBtn.classList.remove("listening");
    micBtn.textContent = "Voice";
  };

  micBtn.addEventListener("click", () => {
    if (micActive) {
      recognition.stop();
    } else {
      try {
        recognition.start();
        micActive = true;
        micBtn.classList.add("listening");
        micBtn.textContent = "Listening";
      } catch (err) {
        console.warn("Speech recognition start failed:", err);
      }
    }
  });
} else {
  micBtn.disabled = true;
  micBtn.title = "Voice commands unavailable in this browser; type below or speak to Jarvis.";
}

document.querySelectorAll(".chip-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    const cmdText = btn.dataset.cmd || "";
    sendVoiceCommand(cmdText);
  });
});

arCmdForm.addEventListener("submit", (e) => {
  e.preventDefault();
  const txt = arCmdInput.value.trim();
  if (!txt) return;
  arCmdInput.value = "";
  sendVoiceCommand(txt);
});

// ---------------------------------------------------------------------------
// Resize & render loop
// ---------------------------------------------------------------------------
window.addEventListener("resize", () => {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
});

renderer.setAnimationLoop((_timestamp, frame) => {
  if (frame && inARSession) {
    const refSpace = renderer.xr.getReferenceSpace();
    const session = renderer.xr.getSession();

    if (!hitTestSourceRequested && session) {
      session.requestReferenceSpace("viewer").then((viewerSpace) => {
        session.requestHitTestSource({ space: viewerSpace }).then((src) => {
          hitTestSource = src;
        });
      });
      hitTestSourceRequested = true;
    }

    if (hitTestSource && refSpace) {
      const results = frame.getHitTestResults(hitTestSource);
      if (results.length > 0) {
        const hit = results[0];
        const pose = hit.getPose(refSpace);
        if (pose) {
          reticle.visible = !userPlacedInAR;
          reticle.matrix.fromArray(pose.transform.matrix);
          if (!userPlacedInAR) {
            statusHint.textContent = "Desk surface detected — tap to place hologram";
          }
        }
      } else {
        reticle.visible = false;
      }
    }
  }

  // Smooth scale interpolation
  const currentScale = hologramRoot.scale.x;
  const nextScale = currentScale + (targetScale - currentScale) * 0.16;
  hologramRoot.scale.setScalar(nextScale);

  // Gentle hologram rotation
  if (autoRotate && hologramAnchor.visible) {
    hologramRoot.rotation.y += 0.0065;
  }

  if (controls.enabled) {
    controls.update();
  }

  renderer.render(scene, camera);
  updateLabelPositions();
});

// Boot
setupWebXR();
hydrateInitialState();
connectWebSocket();
