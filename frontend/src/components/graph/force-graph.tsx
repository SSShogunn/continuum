import { useEffect, useRef, type RefObject } from "react";
import { select } from "d3-selection";
import { zoom as d3Zoom, zoomIdentity, type ZoomBehavior, type ZoomTransform } from "d3-zoom";
import { entityColor } from "./entity-palette";
import type { LayoutRequest, LayoutResponse } from "./layout.worker";

export interface GraphNodeInput {
  id: string;
  label: string;
  type: string;
  degree: number;
}

export interface GraphEdgeInput {
  id: string;
  source: string;
  target: string;
  predicate: string;
}

export interface ForceGraphHandle {
  zoomBy(factor: number): void;
  fit(): void;
  relayout(): void;
  focusNode(id: string): void;
}

interface SimNode {
  id: string;
  x?: number;
  y?: number;
  fx?: number | null;
  fy?: number | null;
  label: string;
  type: string;
  degree: number;
  r: number;
  pinned: boolean;
}

interface SimEdge {
  id: string;
  predicate: string;
  source: SimNode;
  target: SimNode;
}

type RGB = [number, number, number];

interface Palette {
  surface: RGB;
  grid: RGB;
  gridAlpha: number;
  line: RGB;
  text: RGB;
  muted: RGB;
  accent: RGB;
}

const MIN_SCALE = 0.08;
const MAX_SCALE = 6;
const CURVATURE = 0.11;
const LABEL_PX = 11;
const EDGE_LABEL_PX = 9.5;
const OUTLINE_MIN_SCALE = 0.35;
const TAU = Math.PI * 2;

function rgba(c: RGB, alpha: number) {
  return `rgba(${c[0]}, ${c[1]}, ${c[2]}, ${alpha})`;
}

function radiusFor(degree: number) {
  return Math.min(22, 5 + Math.sqrt(degree) * 2.4);
}

// getComputedStyle hands back whatever notation the token was authored in
// (hex, rgba(), oklch()) — painting one pixel and reading it back is the only
// parse that covers all of them, and it recovers the token's own alpha too.
function readPalette(el: HTMLElement): Palette {
  const probe = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  const styles = getComputedStyle(el);

  function read(token: string, fallback: RGB): { rgb: RGB; alpha: number } {
    const value = styles.getPropertyValue(token).trim();
    if (!probe || !value) return { rgb: fallback, alpha: 1 };
    probe.clearRect(0, 0, 1, 1);
    probe.fillStyle = "#000000";
    probe.fillStyle = value;
    probe.fillRect(0, 0, 1, 1);
    const d = probe.getImageData(0, 0, 1, 1).data;
    return { rgb: [d[0], d[1], d[2]], alpha: d[3] / 255 };
  }

  const border = read("--border", [128, 128, 128]);
  return {
    surface: read("--card", [26, 28, 31]).rgb,
    grid: border.rgb,
    gridAlpha: border.alpha,
    line: border.rgb,
    text: read("--foreground", [240, 240, 240]).rgb,
    muted: read("--muted-foreground", [160, 160, 160]).rgb,
    accent: read("--primary", [224, 86, 60]).rgb,
  };
}

function roundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number
) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

function truncate(text: string, max: number) {
  return text.length <= max ? text : `${text.slice(0, max - 1)}…`;
}

export function ForceGraph({
  nodes,
  edges,
  theme,
  selectedId,
  matchedIds,
  onSelect,
  handleRef,
}: {
  nodes: GraphNodeInput[];
  edges: GraphEdgeInput[];
  theme: "light" | "dark";
  selectedId: string | null;
  matchedIds: ReadonlySet<string> | null;
  onSelect: (id: string | null) => void;
  handleRef: RefObject<ForceGraphHandle | null>;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const workerRef = useRef<Worker | null>(null);
  const generationRef = useRef(0);
  const draggingRef = useRef<SimNode | null>(null);
  const nodeIndexRef = useRef<Map<string, number>>(new Map());
  const nodeByIdRef = useRef<Map<string, SimNode>>(new Map());
  const simNodesRef = useRef<SimNode[]>([]);
  const simEdgesRef = useRef<SimEdge[]>([]);
  const adjacencyRef = useRef<Map<string, Set<string>>>(new Map());
  const positionsRef = useRef<Map<string, { x: number; y: number; pinned: boolean }>>(new Map());
  const byDegreeRef = useRef<SimNode[]>([]);

  const paletteRef = useRef<Palette | null>(null);
  const transformRef = useRef<ZoomTransform>(zoomIdentity);
  const zoomRef = useRef<ZoomBehavior<HTMLCanvasElement, unknown> | null>(null);
  const sizeRef = useRef({ width: 0, height: 0 });

  const selectedRef = useRef<string | null>(selectedId);
  const matchedRef = useRef<ReadonlySet<string> | null>(matchedIds);
  const hoverRef = useRef<string | null>(null);
  const themeRef = useRef(theme);

  const rafRef = useRef<number | null>(null);
  const tweenRef = useRef<number | null>(null);
  const fadeRef = useRef({ start: 0, active: false });
  const needsFitRef = useRef(false);
  const fitRef = useRef<() => void>(() => {});
  // d3-zoom stamps its transform onto the canvas element when a behavior is
  // attached, so re-running the setup effect would snap the view back to the
  // identity transform. Callbacks reach it through a ref to keep that effect
  // mounted exactly once.
  const onSelectRef = useRef(onSelect);

  // ── drawing ────────────────────────────────────────────────────────────────
  const drawRef = useRef<() => void>(() => {});
  const requestDrawRef = useRef<() => void>(() => {});

  useEffect(() => {
    function requestDraw() {
      if (rafRef.current !== null) return;
      rafRef.current = requestAnimationFrame(() => {
        rafRef.current = null;
        drawRef.current();
      });
    }
    requestDrawRef.current = requestDraw;

    drawRef.current = function draw() {
      const canvas = canvasRef.current;
      const palette = paletteRef.current;
      if (!canvas || !palette) return;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;

      const { width, height } = sizeRef.current;
      if (width === 0 || height === 0) return;

      const dpr = window.devicePixelRatio || 1;
      const t = transformRef.current;
      const k = t.k;
      const simNodes = simNodesRef.current;
      const simEdges = simEdgesRef.current;
      const mode = themeRef.current;

      let fade = 1;
      if (fadeRef.current.active) {
        fade = Math.min((performance.now() - fadeRef.current.start) / 420, 1);
        fade = 1 - Math.pow(1 - fade, 3);
        if (fade >= 1) fadeRef.current.active = false;
        else requestDraw();
      }

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = rgba(palette.surface, 1);
      ctx.fillRect(0, 0, width, height);

      ctx.translate(t.x, t.y);
      ctx.scale(k, k);

      // Plotting grid — a drafting-sheet reference that pans with the layout so
      // panning a large graph never feels like sliding across an empty void.
      const step = k < 0.35 ? 240 : k < 0.9 ? 120 : 60;
      const x0 = Math.floor(-t.x / k / step) * step;
      const y0 = Math.floor(-t.y / k / step) * step;
      const x1 = (width - t.x) / k;
      const y1 = (height - t.y) / k;
      const dot = 1 / k;
      ctx.fillStyle = rgba(palette.grid, Math.min(1, palette.gridAlpha * 1.8) * fade);
      for (let x = x0; x < x1; x += step) {
        for (let y = y0; y < y1; y += step) {
          ctx.fillRect(x, y, dot, dot);
        }
      }

      const focusId = hoverRef.current ?? selectedRef.current;
      const neighbors = focusId ? adjacencyRef.current.get(focusId) : null;
      const matched = matchedRef.current;

      function nodeEmphasis(id: string) {
        if (focusId) return id === focusId || neighbors?.has(id) ? 1 : 0.16;
        if (matched) return matched.has(id) ? 1 : 0.14;
        return 1;
      }

      const pad = 24 / k + 22;
      const viewMinX = -t.x / k - pad;
      const viewMinY = -t.y / k - pad;
      const viewMaxX = (width - t.x) / k + pad;
      const viewMaxY = (height - t.y) / k + pad;
      function inView(x: number, y: number) {
        return x >= viewMinX && x <= viewMaxX && y >= viewMinY && y <= viewMaxY;
      }

      const showArrows = k > 0.6;
      const linePaths = new Map<number, Path2D>();
      const arrowPaths = new Map<number, Path2D>();
      const focusLines = new Path2D();
      const focusArrows = new Path2D();
      const focusedEdges: SimEdge[] = [];

      for (const e of simEdges) {
        const s = e.source;
        const d = e.target;
        if (s.x == null || s.y == null || d.x == null || d.y == null) continue;
        const cx = (s.x + d.x) / 2 - (d.y - s.y) * CURVATURE;
        const cy = (s.y + d.y) / 2 + (d.x - s.x) * CURVATURE;
        if (
          Math.max(s.x, d.x, cx) < viewMinX ||
          Math.min(s.x, d.x, cx) > viewMaxX ||
          Math.max(s.y, d.y, cy) < viewMinY ||
          Math.min(s.y, d.y, cy) > viewMaxY
        ) {
          continue;
        }

        if (focusId != null && (s.id === focusId || d.id === focusId)) {
          focusedEdges.push(e);
          focusLines.moveTo(s.x, s.y);
          focusLines.quadraticCurveTo(cx, cy, d.x, d.y);
          appendArrow(focusArrows, cx, cy, d, k);
          continue;
        }

        let alpha = 0.42;
        if (focusId) alpha = 0.05;
        else if (matched) alpha = matched.has(s.id) || matched.has(d.id) ? 0.42 : 0.06;

        let line = linePaths.get(alpha);
        if (!line) {
          line = new Path2D();
          linePaths.set(alpha, line);
        }
        line.moveTo(s.x, s.y);
        line.quadraticCurveTo(cx, cy, d.x, d.y);

        if (showArrows) {
          let arrow = arrowPaths.get(alpha);
          if (!arrow) {
            arrow = new Path2D();
            arrowPaths.set(alpha, arrow);
          }
          appendArrow(arrow, cx, cy, d, k);
        }
      }

      ctx.lineCap = "round";
      ctx.lineWidth = 1.1 / k;
      for (const [alpha, path] of linePaths) {
        ctx.strokeStyle = rgba(palette.line, alpha * fade);
        ctx.stroke(path);
      }
      ctx.lineWidth = 1.3 / k;
      for (const [alpha, path] of arrowPaths) {
        ctx.strokeStyle = rgba(palette.line, Math.min(1, alpha * 1.3) * fade);
        ctx.stroke(path);
      }
      if (focusedEdges.length > 0) {
        ctx.strokeStyle = rgba(palette.accent, 0.85);
        ctx.lineWidth = 1.7 / k;
        ctx.stroke(focusLines);
        ctx.strokeStyle = rgba(palette.accent, 0.95);
        ctx.lineWidth = 1.3 / k;
        ctx.stroke(focusArrows);
      }

      const nodeGroups = new Map<string, { color: string; alpha: number; path: Path2D }>();
      const visibleNodes: SimNode[] = [];
      for (const n of simNodes) {
        if (n.x == null || n.y == null || !inView(n.x, n.y)) continue;
        visibleNodes.push(n);
        const alpha = nodeEmphasis(n.id);
        const color = entityColor(n.type, mode);
        const key = `${color}|${alpha}`;
        let group = nodeGroups.get(key);
        if (!group) {
          group = { color, alpha, path: new Path2D() };
          nodeGroups.set(key, group);
        }
        group.path.moveTo(n.x + n.r, n.y);
        group.path.arc(n.x, n.y, n.r, 0, TAU);
      }

      const outline = k >= OUTLINE_MIN_SCALE;
      ctx.lineWidth = 1.6 / k;
      ctx.strokeStyle = rgba(palette.surface, 0.9);
      for (const group of nodeGroups.values()) {
        ctx.globalAlpha = group.alpha * fade;
        ctx.fillStyle = group.color;
        ctx.fill(group.path);
        if (outline) ctx.stroke(group.path);
      }
      ctx.globalAlpha = 1;

      if (matched && matched.size > 0) {
        const rings = new Path2D();
        for (const id of matched) {
          const n = nodeByIdRef.current.get(id);
          if (!n || n.x == null || n.y == null || !inView(n.x, n.y)) continue;
          if (id === selectedRef.current || id === hoverRef.current) continue;
          const r = n.r + 4 / k + 1.5;
          rings.moveTo(n.x + r, n.y);
          rings.arc(n.x, n.y, r, 0, TAU);
        }
        ctx.strokeStyle = rgba(palette.accent, 0.75);
        ctx.lineWidth = 1.4 / k;
        ctx.stroke(rings);
      }

      const hovered = hoverRef.current ? nodeByIdRef.current.get(hoverRef.current) : null;
      if (hovered && hovered.id !== selectedRef.current && hovered.x != null && hovered.y != null) {
        ctx.strokeStyle = rgba(palette.text, 0.7);
        ctx.lineWidth = 1.4 / k;
        ctx.beginPath();
        ctx.arc(hovered.x, hovered.y, hovered.r + 4 / k + 1.5, 0, TAU);
        ctx.stroke();
      }

      const selected = selectedRef.current ? nodeByIdRef.current.get(selectedRef.current) : null;
      if (selected && selected.x != null && selected.y != null) {
        ctx.strokeStyle = rgba(palette.accent, 0.95);
        ctx.lineWidth = 1.8 / k;
        ctx.beginPath();
        ctx.arc(selected.x, selected.y, selected.r + 5 / k + 2, 0, TAU);
        ctx.stroke();
        ctx.strokeStyle = rgba(palette.accent, 0.32);
        ctx.lineWidth = 1 / k;
        ctx.beginPath();
        ctx.arc(selected.x, selected.y, selected.r + 10 / k + 2, 0, TAU);
        ctx.stroke();
      }

      const labelNodes: SimNode[] = [];
      const byId = nodeByIdRef.current;
      if (focusId) {
        for (const id of [focusId, ...(neighbors ?? [])]) {
          const n = byId.get(id);
          if (n && n.x != null && n.y != null && inView(n.x, n.y)) labelNodes.push(n);
        }
      } else {
        const budget = Math.max(8, Math.round(k * 34));
        const labelled = new Set<string>();
        for (const n of byDegreeRef.current) {
          if (labelNodes.length >= budget) break;
          if (n.x == null || n.y == null || !inView(n.x, n.y)) continue;
          labelNodes.push(n);
          labelled.add(n.id);
        }
        if (matched) {
          for (const id of matched) {
            const n = byId.get(id);
            if (n && !labelled.has(id) && n.x != null && n.y != null && inView(n.x, n.y)) {
              labelNodes.push(n);
            }
          }
        }
      }

      const fontPx = LABEL_PX / k;
      ctx.font = `500 ${fontPx}px "IBM Plex Mono", ui-monospace, monospace`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";

      for (const n of labelNodes) {
        const isFocus = n.id === focusId;
        const text = truncate(n.label, isFocus ? 40 : 24);
        const y = n.y! + n.r + fontPx * 0.95;
        const w = ctx.measureText(text).width;
        const padX = 4 / k;
        const padY = 2.5 / k;

        ctx.globalAlpha = nodeEmphasis(n.id) * fade;
        ctx.fillStyle = rgba(palette.surface, 0.86);
        roundedRect(
          ctx,
          n.x! - w / 2 - padX,
          y - fontPx / 2 - padY,
          w + padX * 2,
          fontPx + padY * 2,
          3 / k
        );
        ctx.fill();
        ctx.fillStyle = rgba(palette.text, isFocus ? 1 : 0.82);
        ctx.fillText(text, n.x!, y);
        ctx.globalAlpha = 1;
      }

      // ── predicate labels, only for the focused neighbourhood ──
      if (focusedEdges.length > 0 && focusedEdges.length <= 24 && k > 0.35) {
        const edgeFont = EDGE_LABEL_PX / k;
        ctx.font = `500 ${edgeFont}px "IBM Plex Mono", ui-monospace, monospace`;
        for (const e of focusedEdges) {
          const s = e.source;
          const d = e.target;
          const mx = (s.x! + d.x!) / 2;
          const my = (s.y! + d.y!) / 2;
          const cx = mx - (d.y! - s.y!) * CURVATURE;
          const cy = my + (d.x! - s.x!) * CURVATURE;
          const px = 0.25 * s.x! + 0.5 * cx + 0.25 * d.x!;
          const py = 0.25 * s.y! + 0.5 * cy + 0.25 * d.y!;
          const text = truncate(e.predicate.replace(/_/g, " "), 26);
          const w = ctx.measureText(text).width;
          ctx.fillStyle = rgba(palette.surface, 0.94);
          roundedRect(
            ctx,
            px - w / 2 - 4 / k,
            py - edgeFont / 2 - 2.5 / k,
            w + 8 / k,
            edgeFont + 5 / k,
            3 / k
          );
          ctx.fill();
          ctx.fillStyle = rgba(palette.accent, 0.95);
          ctx.fillText(text, px, py);
        }
      }

      ctx.setTransform(1, 0, 0, 1, 0, 0);
    };

    return () => {
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    };
  }, []);

  // Every draw input the canvas reads lives in a ref, so props are mirrored
  // once per render and a repaint is queued from the same place.
  useEffect(() => {
    selectedRef.current = selectedId;
    matchedRef.current = matchedIds;
    themeRef.current = theme;
    onSelectRef.current = onSelect;
    requestDrawRef.current();
  });

  // ── simulation ─────────────────────────────────────────────────────────────
  useEffect(() => {
    const cached = positionsRef.current;
    const simNodes: SimNode[] = nodes.map((n) => {
      const prev = cached.get(n.id);
      const node: SimNode = {
        id: n.id,
        label: n.label,
        type: n.type,
        degree: n.degree,
        r: radiusFor(n.degree),
        pinned: prev?.pinned ?? false,
        x: prev?.x,
        y: prev?.y,
      };
      if (node.pinned) {
        node.fx = prev?.x;
        node.fy = prev?.y;
      }
      return node;
    });

    const byId = new Map(simNodes.map((n) => [n.id, n]));
    const indexById = new Map(simNodes.map((n, i) => [n.id, i]));
    const simEdges: SimEdge[] = edges
      .filter((e) => byId.has(e.source) && byId.has(e.target))
      .map((e) => ({
        id: e.id,
        predicate: e.predicate,
        source: byId.get(e.source)!,
        target: byId.get(e.target)!,
      }));

    const adjacency = new Map<string, Set<string>>();
    for (const n of simNodes) adjacency.set(n.id, new Set());
    for (const e of edges) {
      adjacency.get(e.source)?.add(e.target);
      adjacency.get(e.target)?.add(e.source);
    }

    simNodesRef.current = simNodes;
    simEdgesRef.current = simEdges;
    adjacencyRef.current = adjacency;
    nodeByIdRef.current = byId;
    nodeIndexRef.current = indexById;
    byDegreeRef.current = [...simNodes].sort((a, b) => b.degree - a.degree);
    draggingRef.current = null;

    const known = simNodes.reduce((count, n) => count + (cached.has(n.id) ? 1 : 0), 0);
    const firstLayout = simNodes.length > 0 && known < simNodes.length / 2;
    const generation = ++generationRef.current;
    let awaitingFirst = firstLayout;

    let worker = workerRef.current;
    if (!worker) {
      worker = new Worker(new URL("./layout.worker.ts", import.meta.url), { type: "module" });
      workerRef.current = worker;
    }

    worker.onmessage = (event: MessageEvent<LayoutResponse>) => {
      const { positions } = event.data;
      if (event.data.generation !== generationRef.current) return;
      if (positions.length !== simNodes.length * 2) return;
      const store = positionsRef.current;
      const dragging = draggingRef.current;
      for (let i = 0; i < simNodes.length; i++) {
        const n = simNodes[i];
        if (n !== dragging) {
          n.x = positions[i * 2];
          n.y = positions[i * 2 + 1];
        }
        const entry = store.get(n.id);
        if (entry) {
          entry.x = n.x!;
          entry.y = n.y!;
          entry.pinned = n.pinned;
        } else {
          store.set(n.id, { x: n.x!, y: n.y!, pinned: n.pinned });
        }
      }
      if (awaitingFirst) {
        awaitingFirst = false;
        fadeRef.current = { start: performance.now(), active: true };
        needsFitRef.current = true;
        if (sizeRef.current.width > 0) {
          needsFitRef.current = false;
          fitRef.current();
        }
      }
      requestDrawRef.current();
    };

    const request: LayoutRequest = {
      type: "init",
      generation,
      presettle: firstLayout,
      nodes: simNodes.map((n) => ({
        r: n.r,
        x: n.x ?? null,
        y: n.y ?? null,
        pinned: n.pinned,
      })),
      edges: simEdges.map((e) => [indexById.get(e.source.id)!, indexById.get(e.target.id)!]),
    };
    worker.postMessage(request);
    requestDrawRef.current();
  }, [nodes, edges, handleRef]);

  useEffect(
    () => () => {
      workerRef.current?.terminate();
      workerRef.current = null;
    },
    []
  );

  // ── canvas setup: palette, sizing, zoom, pointer ───────────────────────────
  useEffect(() => {
    const container = containerRef.current;
    const canvas = canvasRef.current;
    if (!container || !canvas) return;

    paletteRef.current = readPalette(container);

    const observer = new ResizeObserver(() => {
      const rect = container.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      sizeRef.current = { width: rect.width, height: rect.height };
      canvas.width = Math.round(rect.width * dpr);
      canvas.height = Math.round(rect.height * dpr);
      canvas.style.width = `${rect.width}px`;
      canvas.style.height = `${rect.height}px`;
      // The first layout finishes before the observer reports a size, so the
      // pending fit is claimed here rather than dropped on a zero-width canvas.
      if (needsFitRef.current && rect.width > 0) {
        needsFitRef.current = false;
        fitRef.current();
      }
      requestDrawRef.current();
    });
    observer.observe(container);

    function worldFromEvent(event: { clientX: number; clientY: number }) {
      const rect = canvas!.getBoundingClientRect();
      const t = transformRef.current;
      return {
        x: (event.clientX - rect.left - t.x) / t.k,
        y: (event.clientY - rect.top - t.y) / t.k,
      };
    }

    function hitTest(event: { clientX: number; clientY: number }): SimNode | null {
      const { x, y } = worldFromEvent(event);
      const slack = 6 / transformRef.current.k;
      let best: SimNode | null = null;
      let bestDist = Infinity;
      for (const n of simNodesRef.current) {
        if (n.x == null || n.y == null) continue;
        const dist = Math.hypot(n.x - x, n.y - y);
        if (dist <= n.r + slack && dist < bestDist) {
          best = n;
          bestDist = dist;
        }
      }
      return best;
    }

    const zoomBehavior = d3Zoom<HTMLCanvasElement, unknown>()
      .scaleExtent([MIN_SCALE, MAX_SCALE])
      .filter((event: Event) => {
        if (event.type === "wheel") return true;
        if ((event as MouseEvent).button) return false;
        const source = event as unknown as { clientX?: number; clientY?: number };
        if (source.clientX == null) return true;
        return hitTest(source as { clientX: number; clientY: number }) === null;
      })
      .on("zoom", (event: { transform: ZoomTransform }) => {
        transformRef.current = event.transform;
        requestDrawRef.current();
      });

    zoomRef.current = zoomBehavior;
    const selection = select(canvas);
    selection.call(zoomBehavior).on("dblclick.zoom", null);

    let pointerStart: { x: number; y: number } | null = null;
    let moved = false;

    function onPointerDown(event: PointerEvent) {
      if (event.button !== 0) return;
      const hit = hitTest(event);
      pointerStart = { x: event.clientX, y: event.clientY };
      moved = false;
      if (!hit) return;
      draggingRef.current = hit;
      canvas!.setPointerCapture(event.pointerId);
      moveDragged(hit, worldFromEvent(event));
    }

    function moveDragged(node: SimNode, world: { x: number; y: number }) {
      node.fx = world.x;
      node.fy = world.y;
      node.x = world.x;
      node.y = world.y;
      const index = nodeIndexRef.current.get(node.id);
      if (index === undefined) return;
      const message: LayoutRequest = { type: "drag", index, x: world.x, y: world.y };
      workerRef.current?.postMessage(message);
    }

    function onPointerMove(event: PointerEvent) {
      if (pointerStart && !moved) {
        moved = Math.hypot(event.clientX - pointerStart.x, event.clientY - pointerStart.y) > 4;
      }
      const dragging = draggingRef.current;
      if (dragging) {
        moveDragged(dragging, worldFromEvent(event));
        requestDrawRef.current();
        return;
      }
      const hit = hitTest(event);
      const id = hit?.id ?? null;
      canvas!.style.cursor = id ? "pointer" : "grab";
      if (id !== hoverRef.current) {
        hoverRef.current = id;
        requestDrawRef.current();
      }
    }

    function onPointerUp(event: PointerEvent) {
      const dragging = draggingRef.current;
      if (dragging) {
        dragging.pinned = true;
        positionsRef.current.set(dragging.id, {
          x: dragging.fx ?? dragging.x ?? 0,
          y: dragging.fy ?? dragging.y ?? 0,
          pinned: true,
        });
        const message: LayoutRequest = { type: "release" };
        workerRef.current?.postMessage(message);
        if (canvas!.hasPointerCapture(event.pointerId)) {
          canvas!.releasePointerCapture(event.pointerId);
        }
      }
      if (!moved) {
        const hit = hitTest(event);
        onSelectRef.current(hit?.id ?? null);
      }
      draggingRef.current = null;
      pointerStart = null;
    }

    function onPointerLeave() {
      if (hoverRef.current !== null) {
        hoverRef.current = null;
        requestDrawRef.current();
      }
    }

    canvas.addEventListener("pointerdown", onPointerDown);
    canvas.addEventListener("pointermove", onPointerMove);
    canvas.addEventListener("pointerup", onPointerUp);
    canvas.addEventListener("pointerleave", onPointerLeave);

    return () => {
      observer.disconnect();
      selection.on(".zoom", null);
      canvas.removeEventListener("pointerdown", onPointerDown);
      canvas.removeEventListener("pointermove", onPointerMove);
      canvas.removeEventListener("pointerup", onPointerUp);
      canvas.removeEventListener("pointerleave", onPointerLeave);
    };
  }, []);

  useEffect(() => {
    if (containerRef.current) paletteRef.current = readPalette(containerRef.current);
    requestDrawRef.current();
  }, [theme]);

  // ── imperative controls ────────────────────────────────────────────────────
  useEffect(() => {
    const canvas = canvasRef.current;

    function applyTransform(target: ZoomTransform, animate: boolean) {
      const zoomBehavior = zoomRef.current;
      if (!canvas || !zoomBehavior) return;
      if (tweenRef.current !== null) cancelAnimationFrame(tweenRef.current);

      const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      if (!animate || reduced) {
        zoomBehavior.transform(select(canvas), target);
        return;
      }
      const start = transformRef.current;
      const t0 = performance.now();
      const step = (now: number) => {
        const p = Math.min((now - t0) / 320, 1);
        const e = 1 - Math.pow(1 - p, 3);
        const k = start.k * Math.pow(target.k / start.k, e);
        const x = start.x + (target.x - start.x) * e;
        const y = start.y + (target.y - start.y) * e;
        zoomBehavior.transform(select(canvas), zoomIdentity.translate(x, y).scale(k));
        tweenRef.current = p < 1 ? requestAnimationFrame(step) : null;
      };
      tweenRef.current = requestAnimationFrame(step);
    }

    function fit() {
      const { width, height } = sizeRef.current;
      const simNodes = simNodesRef.current;
      if (width === 0 || simNodes.length === 0) return;
      let minX = Infinity;
      let minY = Infinity;
      let maxX = -Infinity;
      let maxY = -Infinity;
      for (const n of simNodes) {
        if (n.x == null || n.y == null) continue;
        minX = Math.min(minX, n.x - n.r);
        minY = Math.min(minY, n.y - n.r);
        maxX = Math.max(maxX, n.x + n.r);
        maxY = Math.max(maxY, n.y + n.r);
      }
      if (!Number.isFinite(minX)) return;
      const pad = 56;
      const k = Math.max(
        MIN_SCALE,
        Math.min(
          2.2,
          Math.min((width - pad * 2) / (maxX - minX || 1), (height - pad * 2) / (maxY - minY || 1))
        )
      );
      applyTransform(
        zoomIdentity
          .translate(width / 2 - ((minX + maxX) / 2) * k, height / 2 - ((minY + maxY) / 2) * k)
          .scale(k),
        true
      );
    }

    fitRef.current = fit;

    handleRef.current = {
      fit,
      zoomBy(factor) {
        const { width, height } = sizeRef.current;
        const t = transformRef.current;
        const k = Math.max(MIN_SCALE, Math.min(MAX_SCALE, t.k * factor));
        const cx = width / 2;
        const cy = height / 2;
        applyTransform(
          zoomIdentity.translate(cx - ((cx - t.x) / t.k) * k, cy - ((cy - t.y) / t.k) * k).scale(k),
          true
        );
      },
      relayout() {
        for (const n of simNodesRef.current) {
          n.pinned = false;
          n.fx = null;
          n.fy = null;
          positionsRef.current.delete(n.id);
        }
        const message: LayoutRequest = { type: "relayout" };
        workerRef.current?.postMessage(message);
      },
      focusNode(id) {
        const node = simNodesRef.current.find((n) => n.id === id);
        const { width, height } = sizeRef.current;
        if (!node || node.x == null || width === 0) return;
        const k = Math.max(transformRef.current.k, 1.15);
        applyTransform(
          zoomIdentity.translate(width / 2 - node.x * k, height / 2 - node.y! * k).scale(k),
          true
        );
      },
    };

    return () => {
      if (tweenRef.current !== null) cancelAnimationFrame(tweenRef.current);
      handleRef.current = null;
    };
  }, [handleRef]);

  return (
    <div ref={containerRef} className="absolute inset-0">
      <canvas
        ref={canvasRef}
        role="img"
        aria-label={`Force-directed plot of ${nodes.length} entities and ${edges.length} relations. The entity index lists the same entities as keyboard-reachable buttons.`}
        className="block size-full touch-none"
        style={{ cursor: "grab" }}
      />
    </div>
  );
}

function appendArrow(path: Path2D, cx: number, cy: number, target: SimNode, k: number) {
  const dx = target.x! - cx;
  const dy = target.y! - cy;
  const len = Math.hypot(dx, dy) || 1;
  const ux = dx / len;
  const uy = dy / len;
  const gap = target.r + 3.5 / k;
  const tipX = target.x! - ux * gap;
  const tipY = target.y! - uy * gap;
  const size = 5 / k;
  path.moveTo(tipX - ux * size - uy * size * 0.62, tipY - uy * size + ux * size * 0.62);
  path.lineTo(tipX, tipY);
  path.lineTo(tipX - ux * size + uy * size * 0.62, tipY - uy * size - ux * size * 0.62);
}
