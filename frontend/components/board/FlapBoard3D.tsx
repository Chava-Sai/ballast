"use client";

/*
 * The departure board, in 3D. Every cell is a real split-flap: three instanced layers
 * (next character's upper half, current character's lower half, and a hinged flap whose
 * front carries the current upper half and whose back carries the next lower half).
 * A cell turns its drum one character per step until it reaches its target, like the
 * hardware. Lettering comes from a glyph atlas drawn in Barlow Condensed; light follows
 * the pointer. Rendering is on demand: idle boards draw nothing.
 */

import { Canvas, useFrame, useThree, type ThreeEvent } from "@react-three/fiber";
import { useEffect, useMemo } from "react";
import * as THREE from "three";
import {
  BOARD_COLORS,
  BOARD_H,
  BOARD_W,
  CELL_H,
  CELL_W,
  DRUM,
  DRUM_INDEX,
  FRAME,
  GAP_Y,
  HEADER_H,
  PITCH_X,
  PITCH_Y,
  ROWS,
  WIDTH,
  boardLines,
  cellColor,
  columnStart,
  type BoardRow,
} from "@/lib/board";

const STEP_S = 0.055; // one drum step
const COUNT = ROWS * WIDTH;
const ATLAS_COLS = 8;
const ATLAS_ROWS = Math.ceil(DRUM.length / ATLAS_COLS);
const GLYPH_H = 148;
const GLYPH_W = Math.round((GLYPH_H * CELL_W) / CELL_H); // same aspect as a cell

/** --ease-in-out token, cubic-bezier(0.77, 0, 0.175, 1), solved exactly (not approximated). */
function bezier(x1: number, y1: number, x2: number, y2: number) {
  const cx = 3 * x1, bx = 3 * (x2 - x1) - cx, ax = 1 - cx - bx;
  const cy = 3 * y1, by = 3 * (y2 - y1) - cy, ay = 1 - cy - by;
  const sx = (t: number) => ((ax * t + bx) * t + cx) * t;
  const sy = (t: number) => ((ay * t + by) * t + cy) * t;
  const dx = (t: number) => (3 * ax * t + 2 * bx) * t + cx;
  return (x: number) => {
    let t = x;
    for (let i = 0; i < 8; i++) {
      const err = sx(t) - x;
      if (Math.abs(err) < 1e-5) break;
      const d = dx(t);
      if (Math.abs(d) < 1e-6) break;
      t -= err / d;
    }
    return sy(Math.min(1, Math.max(0, t)));
  };
}
const easeInOut = bezier(0.77, 0, 0.175, 1);

const VERT = /* glsl */ `
  attribute vec3 aOffset;
  attribute vec2 aChars;
  attribute float aTheta;
  attribute vec3 aColor;
  uniform float uPart;
  uniform float uHalfH;
  varying vec2 vLocal;
  varying vec2 vChars;
  varying vec3 vColor;
  varying vec3 vN;
  varying vec3 vPos;
  varying float vRow;
  void main() {
    vec3 p = position;
    vec3 n = vec3(0.0, 0.0, 1.0);
    vLocal = vec2(uv.x, p.y / uHalfH);
    if (uPart > 1.5) {
      float c = cos(aTheta);
      float s = sin(aTheta);
      p = vec3(p.x, p.y * c, p.y * s + 0.006);
      n = vec3(0.0, -s, c);
    }
    vec4 wp = modelMatrix * vec4(p + vec3(aOffset.xy, 0.0), 1.0);
    vPos = wp.xyz;
    vN = normalize(mat3(modelMatrix) * n);
    vChars = aChars;
    vColor = aColor;
    vRow = aOffset.z;
    gl_Position = projectionMatrix * viewMatrix * wp;
  }
`;

const FRAG = /* glsl */ `
  uniform sampler2D uAtlas;
  uniform vec2 uGrid;
  uniform float uPart;
  uniform vec3 uLight;
  uniform float uHoverRow;
  uniform vec3 uFlapA;
  uniform vec3 uFlapB;
  varying vec2 vLocal;
  varying vec2 vChars;
  varying vec3 vColor;
  varying vec3 vN;
  varying vec3 vPos;
  varying float vRow;

  float glyph(float ch, vec2 guv) {
    float col = mod(ch, uGrid.x);
    float row = floor(ch / uGrid.x);
    vec2 cell = vec2(col, uGrid.y - 1.0 - row);
    return texture2D(uAtlas, (cell + guv) / uGrid).a;
  }

  void main() {
    float ly = vLocal.y;
    float ch;
    float gv;
    bool front = gl_FrontFacing;
    if (uPart < 0.5) { ch = vChars.y; gv = 0.5 + 0.5 * ly; }
    else if (uPart < 1.5) { ch = vChars.x; gv = 0.5 + 0.5 * ly; }
    else if (front) { ch = vChars.x; gv = 0.5 + 0.5 * ly; }
    else { ch = vChars.y; gv = 0.5 - 0.5 * ly; }

    float a = glyph(ch, vec2(vLocal.x, gv));
    float away = abs(gv - 0.5) * 2.0;
    vec3 base = mix(uFlapA, uFlapB, smoothstep(0.0, 1.0, away));
    float hinge = 1.0 - smoothstep(0.012, 0.03, abs(gv - 0.5));

    vec3 n = normalize(front ? vN : -vN);
    vec3 L = uLight - vPos;
    float d = length(L);
    L /= d;
    float att = 1.0 / (1.0 + 0.05 * d * d);
    float diff = max(dot(n, L), 0.0);
    vec3 V = normalize(cameraPosition - vPos);
    float spec = pow(max(dot(reflect(-L, n), V), 0.0), 36.0);

    // The flap face takes the light; printed lettering stays close to its true colour so
    // yellow reads as yellow and white as white wherever the pointer light is.
    vec3 face = base * (0.6 + 0.75 * diff * att) + vec3(spec * att * 0.16);
    vec3 ink = vColor * (0.9 + 0.18 * diff * att);
    vec3 col = mix(face, ink, a);
    col *= 1.0 - 0.75 * hinge;
    if (abs(vRow - uHoverRow) < 0.5) col *= 1.12;
    gl_FragColor = vec4(col, 1.0);
  }
`;

/**
 * The canvas renders without output colour conversion ("linear"), so colours are written as
 * display sRGB values directly. THREE.Color#set would convert hex to linear and darken them.
 */
function displayColor(hex: string): THREE.Color {
  const n = parseInt(hex.slice(1), 16);
  return new THREE.Color().setRGB(((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255, THREE.LinearSRGBColorSpace);
}

function fontFamily(): string {
  const v = getComputedStyle(document.documentElement).getPropertyValue("--font-condensed").trim();
  return v || "'Barlow Condensed', sans-serif";
}

function drawAtlas(family: string): HTMLCanvasElement {
  const c = document.createElement("canvas");
  c.width = ATLAS_COLS * GLYPH_W;
  c.height = ATLAS_ROWS * GLYPH_H;
  const g = c.getContext("2d")!;
  g.fillStyle = "#fff";
  g.textAlign = "center";
  g.textBaseline = "middle";
  g.font = `700 ${Math.round(GLYPH_H * 0.84)}px ${family}`;
  [...DRUM].forEach((ch, i) => {
    const col = i % ATLAS_COLS;
    const row = Math.floor(i / ATLAS_COLS);
    g.fillText(ch, col * GLYPH_W + GLYPH_W / 2, row * GLYPH_H + GLYPH_H * 0.54);
  });
  return c;
}

function drawHeader(family: string): HTMLCanvasElement {
  const pxPerUnit = 140;
  const c = document.createElement("canvas");
  c.width = Math.round(BOARD_W * pxPerUnit);
  c.height = Math.round(HEADER_H * pxPerUnit);
  const g = c.getContext("2d")!;
  g.fillStyle = BOARD_COLORS.heading;
  g.textBaseline = "middle";
  g.font = `600 ${Math.round(HEADER_H * pxPerUnit * 0.46)}px ${family}`;
  const labels: ["time" | "question" | "via" | "status", string][] = [
    ["time", "TIME"],
    ["question", "QUESTION"],
    ["via", "VIA"],
    ["status", "STATUS"],
  ];
  for (const [key, label] of labels) g.fillText(label, columnStart(key) * PITCH_X * pxPerUnit, c.height * 0.5);
  return c;
}

/**
 * All imperative three.js state lives here, outside React: instanced meshes, per-cell drum
 * state, textures and the pointer light. React only calls these methods.
 */
class FlapEngine {
  readonly meshes: THREE.InstancedMesh[] = [];
  readonly header: THREE.CanvasTexture;
  private readonly atlas: THREE.CanvasTexture;
  private readonly materials: THREE.ShaderMaterial[] = [];
  private readonly chars: THREE.InstancedBufferAttribute;
  private readonly theta: THREE.InstancedBufferAttribute;
  private readonly color: THREE.InstancedBufferAttribute;
  private readonly current = new Uint8Array(COUNT);
  private readonly target = new Uint8Array(COUNT);
  private readonly next = new Uint8Array(COUNT);
  private readonly progress = new Float32Array(COUNT);
  private readonly delay = new Float32Array(COUNT);
  private readonly active = new Uint8Array(COUNT);
  private readonly lightHome = new THREE.Vector3(-4, 2.5, 3);
  private readonly lightTarget = this.lightHome.clone();
  readonly housing = displayColor(BOARD_COLORS.housing);

  constructor(private readonly family: string) {
    this.atlas = new THREE.CanvasTexture(drawAtlas(family));
    this.atlas.anisotropy = 4;
    this.atlas.minFilter = THREE.LinearMipmapLinearFilter;
    this.header = new THREE.CanvasTexture(drawHeader(family));

    const offset = new THREE.InstancedBufferAttribute(new Float32Array(COUNT * 3), 3);
    this.chars = new THREE.InstancedBufferAttribute(new Float32Array(COUNT * 2), 2);
    this.theta = new THREE.InstancedBufferAttribute(new Float32Array(COUNT), 1);
    this.color = new THREE.InstancedBufferAttribute(new Float32Array(COUNT * 3), 3);
    for (let r = 0; r < ROWS; r++) {
      for (let c = 0; c < WIDTH; c++) {
        const i = r * WIDTH + c;
        offset.setXYZ(i, -BOARD_W / 2 + CELL_W / 2 + c * PITCH_X, BOARD_H / 2 - CELL_H / 2 - r * PITCH_Y, r);
        this.color.setXYZ(i, 1, 1, 1);
      }
    }
    const shared = {
      uAtlas: { value: this.atlas },
      uGrid: { value: new THREE.Vector2(ATLAS_COLS, ATLAS_ROWS) },
      uLight: { value: this.lightHome.clone() },
      uHoverRow: { value: -1 },
      uHalfH: { value: CELL_H / 2 },
      uFlapA: { value: displayColor(BOARD_COLORS.flapNearHinge) },
      uFlapB: { value: displayColor(BOARD_COLORS.flapEdge) },
    };
    for (const part of [0, 1, 2]) {
      const geo = new THREE.PlaneGeometry(CELL_W, CELL_H / 2);
      geo.translate(0, part === 1 ? -CELL_H / 4 : CELL_H / 4, 0);
      geo.setAttribute("aOffset", offset);
      geo.setAttribute("aChars", this.chars);
      geo.setAttribute("aTheta", this.theta);
      geo.setAttribute("aColor", this.color);
      const mat = new THREE.ShaderMaterial({
        uniforms: { ...shared, uPart: { value: part } },
        vertexShader: VERT,
        fragmentShader: FRAG,
        side: part === 2 ? THREE.DoubleSide : THREE.FrontSide,
      });
      const mesh = new THREE.InstancedMesh(geo, mat, COUNT);
      mesh.frustumCulled = false;
      this.materials.push(mat);
      this.meshes.push(mesh);
    }
  }

  /** The web font may arrive after the first draw: redraw the lettering with it. */
  redrawLettering() {
    this.atlas.image = drawAtlas(this.family);
    this.atlas.needsUpdate = true;
    this.header.image = drawHeader(this.family);
    this.header.needsUpdate = true;
  }

  /** Retarget every cell. Idle cells start turning after a left-to-right, top-down stagger. */
  setLines(lines: string[], rows: BoardRow[]) {
    for (let r = 0; r < ROWS; r++) {
      for (let c = 0; c < WIDTH; c++) {
        const i = r * WIDTH + c;
        const t = DRUM_INDEX.get(lines[r][c]) ?? 0;
        this.target[i] = t;
        const col = displayColor(cellColor(rows[r], c));
        this.color.setXYZ(i, col.r, col.g, col.b);
        if (!this.active[i] && this.current[i] !== t) {
          this.active[i] = 1;
          this.next[i] = (this.current[i] + 1) % DRUM.length;
          this.progress[i] = 0;
          this.delay[i] = c * 0.012 + r * 0.07 + ((i * 7919) % 13) * 0.004;
          this.chars.setXY(i, this.current[i], this.next[i]);
        }
      }
    }
    this.color.needsUpdate = true;
    this.chars.needsUpdate = true;
  }

  /**
   * Advance flaps and the light. Time-based: on slow frames a cell takes several drum steps
   * at once, so the board lands on schedule at any frame rate. Returns true while moving.
   */
  step(rawDelta: number): boolean {
    const dt = Math.min(rawDelta, 0.5);
    let animating = false;
    let dirty = false;
    for (let i = 0; i < COUNT; i++) {
      if (!this.active[i]) continue;
      animating = true;
      let t = dt;
      if (this.delay[i] > 0) {
        this.delay[i] -= t;
        if (this.delay[i] > 0) continue;
        t = -this.delay[i];
        this.delay[i] = 0;
      }
      this.progress[i] += t / STEP_S;
      while (this.progress[i] >= 1 && this.active[i]) {
        this.current[i] = this.next[i];
        if (this.current[i] === this.target[i]) {
          this.active[i] = 0;
          this.progress[i] = 0;
        } else {
          this.next[i] = (this.current[i] + 1) % DRUM.length;
          this.progress[i] -= 1;
        }
      }
      if (this.active[i]) {
        this.chars.setXY(i, this.current[i], this.next[i]);
        this.theta.setX(i, Math.PI * easeInOut(this.progress[i]));
      } else {
        this.chars.setXY(i, this.current[i], this.current[i]);
        this.theta.setX(i, 0);
      }
      dirty = true;
    }
    if (dirty) {
      this.theta.needsUpdate = true;
      this.chars.needsUpdate = true;
    }
    const light = this.materials[0].uniforms.uLight.value as THREE.Vector3;
    const moving = light.distanceToSquared(this.lightTarget) > 1e-4;
    if (moving) light.lerp(this.lightTarget, 1 - Math.pow(0.82, dt * 60));
    return animating || moving;
  }

  rowAt(y: number): number {
    return Math.floor((BOARD_H / 2 - y + GAP_Y / 2) / PITCH_Y);
  }

  pointer(x: number | null, y = 0) {
    if (x === null) this.lightTarget.copy(this.lightHome);
    else this.lightTarget.set(x, y, 2.6);
  }

  hover(row: number) {
    for (const m of this.materials) m.uniforms.uHoverRow.value = row;
  }

  dispose() {
    for (const m of this.meshes) m.geometry.dispose();
    for (const m of this.materials) m.dispose();
    this.atlas.dispose();
    this.header.dispose();
  }
}

/** Fit the whole housing in view, camera a little below centre (a board hung overhead). */
function fitCamera(cam: THREE.PerspectiveCamera, width: number, height: number) {
  const totalH = BOARD_H + HEADER_H + FRAME * 2;
  const totalW = BOARD_W + FRAME * 2;
  const tan = Math.tan((cam.fov * Math.PI) / 360);
  const dist = Math.max(totalH / 2 / tan, totalW / 2 / (tan * (width / height))) * 1.02;
  cam.position.set(0, -0.35, dist);
  cam.lookAt(0, 0, 0);
  cam.updateProjectionMatrix();
}

function Board({ rows, onRowClick }: { rows: BoardRow[]; onRowClick?: (row: BoardRow) => void }) {
  const { camera, size, invalidate } = useThree();
  const lines = useMemo(() => boardLines(rows), [rows]);
  const engine = useMemo(() => new FlapEngine(fontFamily()), []);

  useEffect(() => () => engine.dispose(), [engine]);

  useEffect(() => {
    let cancelled = false;
    void document.fonts.ready.then(() => {
      if (cancelled) return;
      engine.redrawLettering();
      invalidate();
    });
    return () => {
      cancelled = true;
    };
  }, [engine, invalidate]);

  useEffect(() => {
    engine.setLines(lines, rows);
    invalidate();
  }, [engine, lines, rows, invalidate]);

  useEffect(() => {
    fitCamera(camera as THREE.PerspectiveCamera, size.width, size.height);
    invalidate();
  }, [camera, size, invalidate]);

  useFrame((_, delta) => {
    if (engine.step(delta)) invalidate();
  });

  const setHover = (row: number) => {
    const valid = row >= 0 && row < ROWS && !!rows[row]?.id;
    engine.hover(valid ? row : -1);
    document.body.style.cursor = valid && onRowClick ? "pointer" : "";
  };
  const move = (e: ThreeEvent<PointerEvent>) => {
    engine.pointer(e.point.x, e.point.y);
    setHover(engine.rowAt(e.point.y));
    invalidate();
  };
  const leave = () => {
    engine.pointer(null);
    setHover(-1);
    invalidate();
  };
  const click = (e: ThreeEvent<MouseEvent>) => {
    const row = rows[engine.rowAt(e.point.y)];
    if (row?.id && onRowClick) onRowClick(row);
  };

  const totalH = BOARD_H + HEADER_H + FRAME * 2;
  const centerY = HEADER_H / 2;
  return (
    <group position={[0, -centerY, 0]}>
      {/* housing */}
      <mesh position={[0, centerY, -0.06]}>
        <planeGeometry args={[BOARD_W + FRAME * 2, totalH]} />
        <meshBasicMaterial color={engine.housing} />
      </mesh>
      {/* printed column headings */}
      <mesh position={[0, BOARD_H / 2 + HEADER_H / 2 + 0.04, 0.001]}>
        <planeGeometry args={[BOARD_W, HEADER_H]} />
        <meshBasicMaterial map={engine.header} transparent />
      </mesh>
      {engine.meshes.map((m, i) => (
        <primitive key={i} object={m} />
      ))}
      {/* pointer target */}
      <mesh position={[0, 0, 0.05]} onPointerMove={move} onPointerLeave={leave} onClick={click}>
        <planeGeometry args={[BOARD_W, BOARD_H]} />
        <meshBasicMaterial transparent opacity={0} depthWrite={false} />
      </mesh>
    </group>
  );
}

export default function FlapBoard3D({
  rows,
  onRowClick,
  onReady,
}: {
  rows: BoardRow[];
  onRowClick?: (row: BoardRow) => void;
  onReady?: () => void;
}) {
  return (
    <Canvas
      frameloop="demand"
      dpr={[1, 1.5]}
      linear
      flat
      camera={{ fov: 30, near: 0.1, far: 100, position: [0, -0.35, 20] }}
      gl={{ antialias: true, powerPreference: "high-performance", alpha: true }}
      onCreated={() => onReady?.()}
      aria-hidden
      style={{ touchAction: "pan-y" }}
    >
      <Board rows={rows} onRowClick={onRowClick} />
    </Canvas>
  );
}
