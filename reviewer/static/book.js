import { action, api, element } from "./common.js";
import { placeInSpace, projectNodes } from "./graph-view.js";

const workspace = document.querySelector("#book-workspace");
const canvas = document.querySelector("#knowledge-canvas");
const context = canvas.getContext("2d");
const list = document.querySelector("#node-list");
const search = document.querySelector("#node-search");
const resultCount = document.querySelector("#node-count");
const detail = document.querySelector("#node-detail");
const message = document.querySelector("#graph-status");
const focus = document.querySelector("#focus-neighbors");
const controlHint = document.querySelector("#graph-controls-hint");
const modeButtons = document.querySelectorAll("[data-graph-mode]");

const reviewLevels = { new: "待复习", forgot: "忘记", unclear: "模糊", known: "掌握" };
const beijingOffsetSeconds = 8 * 60 * 60;
const initialAngle = { yaw: 0.45, pitch: -0.25 };
const view = { mode: "3d", scale: 1, x: 0, y: 0, width: 0, height: 0, density: 1, ...initialAngle };
const pointers = new Map();
let graph, nodes, neighbors, space, selected, hovered, gesture;
let hits = new Set();
let visibleNodes = [];

function nodeLayout(data) {
  const adjacency = new Map(data.nodes.map((node) => [node.id, []]));
  for (const edge of data.edges) {
    adjacency.get(edge.source).push(edge);
    adjacency.get(edge.target).push(edge);
  }
  const ordered = [...data.nodes].sort((a, b) => adjacency.get(b.id).length - adjacency.get(a.id).length);
  const maxDegree = Math.max(1, adjacency.get(ordered[0].id).length);
  const bounds = new Map();
  bounds.set(ordered[0].id, { ...ordered[0], x: 0, y: 0, radius: 14 });
  let position = 1;
  for (let ring = 1; position < ordered.length; ring += 1) {
    const count = Math.min(ordered.length - position, 5 + ring * 5);
    const radius = 88 + ring * 39;
    for (let index = 0; index < count; index += 1) {
      const node = ordered[position];
      const angle = -Math.PI / 2 + (index / count) * Math.PI * 2 + ring * 0.12;
      bounds.set(node.id, {
        ...node, x: Math.cos(angle) * radius, y: Math.sin(angle) * radius,
        radius: 7 + 5 * adjacency.get(node.id).length / maxDegree,
      });
      position += 1;
    }
  }
  return [bounds, adjacency];
}

function highlightedNeighbors() {
  const related = new Set([selected, hovered]);
  for (const id of [selected, hovered]) {
    for (const edge of neighbors.get(id) || []) {
      related.add(edge.source);
      related.add(edge.target);
    }
  }
  return related;
}

function draw() {
  if (!graph || !view.width || !view.height) return;
  const { width, height, density, scale, x, y } = view;
  context.setTransform(density, 0, 0, density, 0, 0);
  context.clearRect(0, 0, width, height);
  context.fillStyle = "#cbd5c6";
  for (let horizontal = 16; horizontal < width; horizontal += 24) {
    for (let vertical = 16; vertical < height; vertical += 24) context.fillRect(horizontal, vertical, 1, 1);
  }
  context.translate(width / 2 + x, height / 2 + y);
  context.scale(scale, scale);
  const projected = projectNodes(nodes, space, view);
  visibleNodes = [...projected.values()].sort((first, second) => first.depth - second.depth);
  const related = highlightedNeighbors();
  for (const edge of graph.edges) {
    const start = projected.get(edge.source);
    const end = projected.get(edge.target);
    const active = selected === start.id || selected === end.id || hovered === start.id || hovered === end.id;
    const dim = focus.checked && !active;
    context.globalAlpha = active ? 1 : Math.min(1, 0.72 * (start.perspective + end.perspective) / 2);
    context.strokeStyle = dim ? "#e5e9e1" : active ? "#527658" : "#9daa98";
    context.lineWidth = active ? 1.75 / scale : 1 / scale;
    context.beginPath();
    context.moveTo(start.x, start.y);
    context.lineTo(end.x, end.y);
    if (active && !["对比", "相关"].includes(edge.kind)) {
      const angle = Math.atan2(end.y - start.y, end.x - start.x);
      const ax = end.x - Math.cos(angle) * end.radius;
      const ay = end.y - Math.sin(angle) * end.radius;
      context.moveTo(ax - Math.cos(angle - 0.48) * 8, ay - Math.sin(angle - 0.48) * 8);
      context.lineTo(ax, ay);
      context.lineTo(ax - Math.cos(angle + 0.48) * 8, ay - Math.sin(angle + 0.48) * 8);
    }
    context.stroke();
  }
  const labels = [];
  for (const node of visibleNodes) {
    const active = node.id === selected;
    const highlighted = node.id === hovered;
    const dim = !active && !highlighted
      && (focus.checked ? !related.has(node.id) : search.value.trim() && !hits.has(node.id));
    context.globalAlpha = dim || active || highlighted ? 1 : Math.min(1, 0.35 + 0.60 * node.perspective);
    context.beginPath();
    context.arc(node.x, node.y, node.radius, 0, Math.PI * 2);
    context.fillStyle = dim ? "#e3e8df" : active ? "#284e35" : highlighted ? "#466e4e" : "#90ae8b";
    context.fill();
    if (active || highlighted) {
      context.beginPath();
      context.arc(node.x, node.y, node.radius + 4 / scale, 0, Math.PI * 2);
      context.lineWidth = 1.1 / scale;
      context.strokeStyle = "#315f3d";
      context.stroke();
    }
    if (!dim && (nodes.size <= 46 || related.has(node.id) || scale > 1.4)) {
      const priority = active ? 3 : highlighted ? 2 : related.has(node.id) ? 1 : 0;
      labels.push({ node, priority });
    }
  }
  context.globalAlpha = 1;
  drawLabels(labels);
}

function drawLabels(labels) {
  const scale = view.scale;
  const occupied = [];
  context.textAlign = "center";
  context.lineWidth = 3 / scale;
  context.strokeStyle = "#f8faf6";
  context.fillStyle = "#303e30";
  labels.sort((a, b) => b.priority - a.priority || b.node.depth - a.node.depth);
  for (const { node, priority } of labels) {
    const label = node.title.length > 14 ? node.title.slice(0, 13) + "…" : node.title;
    context.font = (priority >= 2 ? "700 " : "500 ") + (13 / scale) + 'px "Microsoft YaHei UI", sans-serif';
    const y = node.y + node.radius + 15 / scale;
    const halfWidth = context.measureText(label).width / 2 + 3 / scale;
    const box = { left: node.x - halfWidth, right: node.x + halfWidth, top: y - 14 / scale, bottom: y + 3 / scale };
    if (occupied.some((other) => box.left < other.right && box.right > other.left
      && box.top < other.bottom && box.bottom > other.top)) continue;
    occupied.push(box);
    context.strokeText(label, node.x, y);
    context.fillText(label, node.x, y);
  }
}

function redrawList() {
  const query = search.value.trim().toLocaleLowerCase();
  const found = graph.nodes.filter((node) => (node.title + " " + node.summary).toLocaleLowerCase().includes(query));
  hits = new Set(found.map((node) => node.id));
  list.replaceChildren(...found.map((node) => {
    const button = action(node.title, () => selectNode(node.id, true, true));
    button.dataset.node = node.id;
    button.setAttribute("aria-pressed", String(node.id === selected));
    return button;
  }));
  resultCount.textContent = query ? found.length + " 个搜索结果" : found.length + " 个知识点";
}

function selectNode(identifier, center = false, fromList = false) {
  const node = nodes.get(identifier);
  if (!node) return;
  selected = identifier;
  if (center) {
    const position = projectNodes(nodes, space, view).get(identifier);
    view.x = -position.x * view.scale;
    view.y = -position.y * view.scale;
  }
  const url = new URL(window.location);
  url.searchParams.set("node", identifier);
  history.replaceState(null, "", url);
  redrawList();
  if (fromList) list.querySelector('[aria-pressed="true"]')?.focus();
  renderDetail(node);
  draw();
  message.textContent = graph.edges.length + " 条关系";
}

function reviewStatus(record) {
  const date = new Date((record.due_at + beijingOffsetSeconds) * 1000).toISOString().slice(0, 10);
  const due = record.due_at * 1000 <= Date.now();
  return "当前掌握程度 " + reviewLevels[record.level] + " · 下次复习 "
    + date + " · " + (due ? "已到期" : "未到期");
}

function renderDetail(node) {
  detail.replaceChildren(
    element("h2", "知识点详情"), element("h3", node.title), element("p", node.summary)
  );
  detail.append(element("h4", "出处"));
  for (const item of node.evidence) {
    detail.append(element("p", "第 " + item.page + " 页 · " + item.quote, "quote"));
  }
  const relations = neighbors.get(node.id);
  if (relations.length) {
    const related = element("div", "", "related");
    for (const relation of relations) {
      const other = nodes.get(relation.source === node.id ? relation.target : relation.source);
      const button = action("", () => selectNode(other.id, true), "related-button");
      const direction = ["相关", "对比"].includes(relation.kind) ? "" : relation.source === node.id ? " →" : " ←";
      button.append(element("span", relation.kind + direction), element("span", other.title));
      button.title = relation.note;
      related.append(button);
    }
    detail.append(element("h4", "相关概念"), related);
  }
  detail.append(element("h4", "复习"));
  if (!graph.signed_in) {
    const link = element("a", "登录后加入复习清单", "text-link");
    link.href = workspace.dataset.loginUrl;
    detail.append(link);
    return;
  }
  const current = graph.progress[node.id];
  if (current) {
    const status = element("p", reviewStatus(current), "subtle");
    status.setAttribute("role", "status");
    detail.append(status);
  }
  const errorMessage = element("p", "", "message error");
  errorMessage.setAttribute("role", "alert");
  errorMessage.hidden = true;
  const actions = element("div", "", "rating-bar");
  const choices = current
    ? ["forgot", "unclear", "known"].map(level => [level, reviewLevels[level]])
    : [["new", "加入复习清单"]];
  for (const [level, label] of choices) {
    actions.append(action(label, async () => {
      errorMessage.hidden = true;
      actions.querySelectorAll("button").forEach((button) => { button.disabled = true; });
      try {
        const url = new URL(workspace.dataset.graphUrl, window.location);
        url.pathname = url.pathname.replace(/\/graph$/, "/nodes/" + node.id + "/review");
        graph.progress[node.id] = await api(url, "POST", { level });
        if (selected === node.id) renderDetail(node);
      } catch (error) {
        errorMessage.textContent = error.message;
        errorMessage.hidden = false;
      } finally {
        actions.querySelectorAll("button").forEach((button) => { button.disabled = false; });
      }
    }, "button quiet"));
  }
  detail.append(actions, errorMessage);
}

function zoom(factor, anchorX = view.width / 2, anchorY = view.height / 2) {
  const updated = Math.max(0.12, Math.min(4.5, view.scale * factor));
  const ratio = updated / view.scale;
  view.x = anchorX - view.width / 2 - (anchorX - view.width / 2 - view.x) * ratio;
  view.y = anchorY - view.height / 2 - (anchorY - view.height / 2 - view.y) * ratio;
  view.scale = updated;
  draw();
}

function centerGraph() {
  if (!nodes) return;
  Object.assign(view, initialAngle);
  const projected = [...projectNodes(nodes, space, view).values()];
  const width = Math.max(130, ...projected.map((node) => Math.abs(node.x) + node.radius));
  const height = Math.max(130, ...projected.map((node) => Math.abs(node.y) + node.radius));
  view.scale = Math.max(.12, Math.min(1.45, (view.width - 48) / (width * 2), (view.height - 58) / (height * 2)));
  view.x = 0;
  view.y = 0;
  draw();
}

new ResizeObserver(() => {
  view.width = canvas.clientWidth;
  view.height = canvas.clientHeight;
  view.density = Math.min(window.devicePixelRatio, 2);
  canvas.width = view.width * view.density;
  canvas.height = view.height * view.density;
  centerGraph();
}).observe(canvas);

function targetAt(position) {
  const x = (position.x - view.width / 2 - view.x) / view.scale;
  const y = (position.y - view.height / 2 - view.y) / view.scale;
  for (let i = visibleNodes.length - 1; i >= 0; i -= 1) {
    const node = visibleNodes[i];
    if (Math.hypot(node.x - x, node.y - y) <= node.radius + 5 / view.scale) return node.id;
  }
  return null;
}

function setHovered(identifier) {
  if (identifier === hovered) return;
  hovered = identifier;
  canvas.classList.toggle("over-node", Boolean(hovered));
  draw();
}

function pointerPosition(event) {
  const box = canvas.getBoundingClientRect();
  return { x: event.clientX - box.left, y: event.clientY - box.top };
}

function pinchPosition() {
  const [first, second] = pointers.values();
  return {
    x: (first.x + second.x) / 2,
    y: (first.y + second.y) / 2,
    distance: Math.hypot(first.x - second.x, first.y - second.y),
  };
}

function dragStart(position, moved = false, pan = false) {
  return { start: position, x: view.x, y: view.y, yaw: view.yaw, pitch: view.pitch, moved, pan };
}

function turn(yaw, pitch) {
  view.yaw = yaw;
  view.pitch = Math.max(-Math.PI / 2, Math.min(Math.PI / 2, pitch));
}

canvas.addEventListener("pointerdown", (event) => {
  if (!nodes || event.button !== 0 || pointers.size === 2) return;
  canvas.setPointerCapture(event.pointerId);
  const position = pointerPosition(event);
  pointers.set(event.pointerId, position);
  gesture = pointers.size === 2 ? pinchPosition() : dragStart(position, false, event.shiftKey);
});
canvas.addEventListener("pointermove", (event) => {
  if (!nodes) return;
  const position = pointerPosition(event);
  if (!pointers.has(event.pointerId)) {
    if (!pointers.size && event.pointerType === "mouse") setHovered(targetAt(position));
    return;
  }
  pointers.set(event.pointerId, position);
  if (pointers.size === 2) {
    const next = pinchPosition();
    view.x += next.x - gesture.x;
    view.y += next.y - gesture.y;
    zoom(Math.max(1, next.distance) / Math.max(1, gesture.distance), next.x, next.y);
    gesture = next;
    return;
  }
  const dx = position.x - gesture.start.x;
  const dy = position.y - gesture.start.y;
  if (!gesture.moved && Math.hypot(dx, dy) <= 4) return;
  gesture.moved = true;
  canvas.classList.add("dragging");
  if (view.mode === "2d" || gesture.pan) {
    view.x = gesture.x + dx;
    view.y = gesture.y + dy;
  } else {
    turn(gesture.yaw + dx * .009, gesture.pitch + dy * .009);
  }
  hovered = null;
  canvas.classList.remove("over-node");
  draw();
});

function finishPointer(event, click = false) {
  if (!pointers.has(event.pointerId)) return;
  if (pointers.size === 1 && click && !gesture.moved) {
    const target = targetAt(pointerPosition(event));
    if (target) selectNode(target);
  }
  pointers.delete(event.pointerId);
  if (pointers.size) {
    gesture = dragStart(pointers.values().next().value, true);
    return;
  }
  gesture = null;
  canvas.classList.remove("dragging");
}

canvas.addEventListener("pointerup", (event) => finishPointer(event, true));
canvas.addEventListener("pointercancel", finishPointer);
canvas.addEventListener("lostpointercapture", finishPointer);
canvas.addEventListener("pointerleave", () => setHovered(null));
canvas.addEventListener("wheel", (event) => {
  if (!nodes || !event.deltaY) return;
  event.preventDefault();
  const { x, y } = pointerPosition(event);
  zoom(event.deltaY > 0 ? .9 : 1.1, x, y);
}, { passive: false });
canvas.addEventListener("keydown", (event) => {
  if (!nodes) return;
  const directions = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
  const direction = directions[event.key];
  if (direction) {
    event.preventDefault();
    const [x, y] = direction;
    if (view.mode === "2d" || event.shiftKey) {
      view.x += x * 24;
      view.y += y * 24;
    } else {
      turn(view.yaw + x * .16, view.pitch + y * .16);
    }
    draw();
  } else if (["+", "=", "-"].includes(event.key)) {
    event.preventDefault();
    zoom(event.key === "-" ? .85 : 1.18);
  }
});
for (const button of modeButtons) {
  button.addEventListener("click", () => {
    if (view.mode === button.dataset.graphMode) return;
    view.mode = button.dataset.graphMode;
    for (const control of modeButtons) {
      control.setAttribute("aria-pressed", String(view.mode === control.dataset.graphMode));
    }
    controlHint.textContent = view.mode === "3d"
      ? "拖动或方向键旋转 · Shift＋拖动平移 · 滚轮或双指缩放"
      : "拖动或方向键平移 · 滚轮或双指缩放";
    setHovered(null);
    centerGraph();
  });
}

search.addEventListener("input", () => { if (graph) { redrawList(); draw(); } });
focus.addEventListener("change", draw);
document.querySelector("#zoom-out").addEventListener("click", () => zoom(.85));
document.querySelector("#zoom-in").addEventListener("click", () => zoom(1.18));
document.querySelector("#zoom-reset").addEventListener("click", centerGraph);

try {
  graph = await api(workspace.dataset.graphUrl);
  [nodes, neighbors] = nodeLayout(graph);
  space = placeInSpace(nodes);
  const requested = new URLSearchParams(window.location.search).get("node");
  centerGraph();
  if (requested !== null && !nodes.has(requested)) {
    message.textContent = "链接指定的知识点已失效。";
    detail.replaceChildren(
      element("h2", "知识点详情"),
      element("p", "链接指定的知识点已失效，请从列表或图谱选择其他知识点。", "message")
    );
    redrawList();
    draw();
  } else {
    selectNode(requested ?? nodes.keys().next().value);
  }
} catch (error) {
  detail.replaceChildren(element("h2", "知识点详情"), element("p", error.message, "message error"));
}
