import {
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  forceX,
  forceY,
  type Simulation,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from "d3-force";

export interface LayoutNodeInit {
  r: number;
  x: number | null;
  y: number | null;
  pinned: boolean;
}

export type LayoutRequest =
  | {
      type: "init";
      generation: number;
      nodes: LayoutNodeInit[];
      edges: [number, number][];
      presettle: boolean;
    }
  | { type: "drag"; index: number; x: number; y: number }
  | { type: "release" }
  | { type: "relayout" };

export interface LayoutResponse {
  generation: number;
  positions: Float32Array;
  settled: boolean;
}

interface Node extends SimulationNodeDatum {
  r: number;
}

const FRAME_BUDGET_MS = 12;
const PRESETTLE_ALPHA = 0.25;

let sim: Simulation<Node, SimulationLinkDatum<Node>> | null = null;
let nodes: Node[] = [];
let scheduled = false;
let generation = 0;

function post(settled: boolean) {
  const positions = new Float32Array(nodes.length * 2);
  for (let i = 0; i < nodes.length; i++) {
    positions[i * 2] = nodes[i].x ?? 0;
    positions[i * 2 + 1] = nodes[i].y ?? 0;
  }
  const message: LayoutResponse = { generation, positions, settled };
  self.postMessage(message, { transfer: [positions.buffer] });
}

function active() {
  return sim !== null && (sim.alpha() > sim.alphaMin() || sim.alphaTarget() > 0);
}

function step() {
  scheduled = false;
  if (!sim) return;
  const start = performance.now();
  while (active() && performance.now() - start < FRAME_BUDGET_MS) sim.tick();
  const running = active();
  post(!running);
  if (running) schedule();
}

function schedule() {
  if (scheduled) return;
  scheduled = true;
  setTimeout(step, 16);
}

function init(request: Extract<LayoutRequest, { type: "init" }>) {
  sim?.stop();
  generation = request.generation;
  nodes = request.nodes.map((n) => {
    const node: Node = { r: n.r };
    if (n.x !== null && n.y !== null) {
      node.x = n.x;
      node.y = n.y;
      if (n.pinned) {
        node.fx = n.x;
        node.fy = n.y;
      }
    }
    return node;
  });
  const links = request.edges.map(([source, target]) => ({ source, target }));

  sim = forceSimulation<Node>(nodes)
    .force(
      "link",
      forceLink<Node, SimulationLinkDatum<Node>>(links)
        .distance((l) => 52 + (l.source as Node).r + (l.target as Node).r)
        .strength(0.32)
    )
    .force("charge", forceManyBody<Node>().strength(-280).distanceMax(900).theta(0.95))
    .force("collide", forceCollide<Node>().radius((d) => d.r + 18).strength(0.85))
    .force("x", forceX(0).strength(0.045))
    .force("y", forceY(0).strength(0.055))
    .alphaDecay(0.026)
    .stop();

  if (request.presettle) {
    while (sim.alpha() > PRESETTLE_ALPHA) sim.tick();
  }
  post(!active());
  schedule();
}

self.onmessage = (event: MessageEvent<LayoutRequest>) => {
  const request = event.data;
  if (request.type === "init") {
    init(request);
    return;
  }
  if (!sim) return;
  if (request.type === "drag") {
    const node = nodes[request.index];
    if (!node) return;
    node.fx = request.x;
    node.fy = request.y;
    sim.alphaTarget(0.24);
    schedule();
  } else if (request.type === "release") {
    sim.alphaTarget(0);
    schedule();
  } else if (request.type === "relayout") {
    for (const node of nodes) {
      node.fx = null;
      node.fy = null;
    }
    sim.alpha(0.9);
    schedule();
  }
};
