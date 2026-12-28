import { action, api, element } from "./common.js";

const task = document.querySelector("#task-status");
if (task?.dataset.running === "1") {
  const poll = async () => {
    try {
      const status = await api(task.dataset.statusUrl);
      if (["ready", "failed"].includes(status.status)) {
        location.reload();
        return;
      }
      const label = status.status === "queued" ? "排队中" : "抽取中";
      document.querySelector("#task-progress").textContent = label + " · " + status.completed_chunks + " / " + status.total_chunks + " 批";
    } catch {
      document.querySelector("#task-progress").textContent = "暂时无法读取进度，正在重试。";
    }
    setTimeout(poll, 2500);
  };
  poll();
}

const editor = document.querySelector("#editor");
if (editor) {
  const get = (id) => document.querySelector("#" + id);
  const fields = get("node-fields");
  const nodeList = get("edit-node-list");
  const warning = get("editor-warning");
  const sourceSelect = get("source-select");
  const save = get("save-draft");
  const publish = get("publish");
  const withdraw = get("withdraw");
  let graph, revision, selected, dirty = false, busy = false;
  let published = editor.dataset.published === "1";

  function message(text, isError = false) {
    warning.replaceChildren();
    if (text) warning.append(element("p", text, "message " + (isError ? "error" : "")));
  }

  function buttons() {
    save.disabled = !graph || !dirty || busy;
    publish.disabled = !graph || busy;
    get("add-node").disabled = !graph || busy;
    get("remove-node").disabled = !selected || busy;
    withdraw.disabled = busy;
    withdraw.hidden = !published;
    get("public-link").hidden = !published;
    get("publication-state").textContent = published ? "已发布" : "未发布";
    get("editor-status").textContent = dirty ? "有未保存的修改" : graph ? "草稿版本 " + revision : "正在加载草稿";
  }

  function changed() {
    dirty = true;
    buttons();
  }

  function renderIndex() {
    nodeList.replaceChildren(...graph.nodes.map((node) => {
      const button = action(node.title || "未命名知识点", () => { selected = node.id; render(); });
      button.setAttribute("aria-pressed", String(node.id === selected));
      return button;
    }));
  }

  function labeled(label, control) {
    const wrapper = element("label", label);
    wrapper.append(control);
    return wrapper;
  }

  function renderNode() {
    const node = graph.nodes.find((item) => item.id === selected);
    if (!node) {
      fields.replaceChildren(element("p", "选择或新建一个知识点。", "subtle"));
      return;
    }
    const title = element("input");
    title.value = node.title;
    title.maxLength = 70;
    title.addEventListener("input", () => {
      node.title = title.value;
      changed();
      renderIndex();
      renderEdges();
    });
    const summary = element("textarea");
    summary.rows = 4;
    summary.maxLength = 1500;
    summary.value = node.summary;
    summary.addEventListener("input", () => { node.summary = summary.value; changed(); });
    fields.replaceChildren(labeled("名称", title), labeled("解释", summary));
    for (const quotation of node.evidence) {
      const entry = element("div", "", "evidence-editor");
      const page = element("input");
      page.type = "number";
      page.min = 1;
      page.value = quotation.page;
      page.addEventListener("input", () => { quotation.page = Number(page.value); changed(); });
      const quote = element("textarea");
      quote.rows = 2;
      quote.maxLength = 160;
      quote.value = quotation.quote;
      quote.addEventListener("input", () => { quotation.quote = quote.value; changed(); });
      const check = action("定位原文", () => {
        sourceSelect.value = String(quotation.page);
        showSource();
      }, "button slim quiet");
      const remove = action("移除出处", () => {
        node.evidence = node.evidence.filter((item) => item !== quotation);
        changed();
        renderNode();
      }, "button slim quiet danger");
      const actions = element("div", "", "toolbar-actions");
      actions.append(check, remove);
      entry.append(labeled("原始页码", page), labeled("引文", quote), actions);
      fields.append(entry);
    }
    if (node.evidence.length < 5) {
      fields.append(action("＋ 添加出处", () => {
        node.evidence.push({ page: Number(sourceSelect.value || 1), quote: "" });
        changed();
        renderNode();
      }, "button quiet"));
    }
  }

  function renderEdges() {
    const labels = new Map(graph.nodes.map((node) => [node.id, node.title || "未命名知识点"]));
    const edgeSource = get("edge-source");
    const edgeTarget = get("edge-target");
    for (const select of [edgeSource, edgeTarget]) {
      const previous = select.value;
      select.replaceChildren(...graph.nodes.map((node) => new Option(labels.get(node.id), node.id)));
      if (labels.has(previous)) select.value = previous;
      else if (select === edgeSource && selected) select.value = selected;
    }
    const related = graph.edges.filter((edge) => edge.source === selected || edge.target === selected);
    const rows = related.map((edge) => {
      const row = element("div", "", "editor-edge");
      const text = element("div");
      text.append(element("strong", labels.get(edge.source) + " → " + labels.get(edge.target)),
        element("p", edge.kind + (edge.note ? " · " + edge.note : ""), "subtle"));
      const revise = action("编辑", () => {
        edgeSource.value = edge.source;
        edgeTarget.value = edge.target;
        get("edge-kind").value = edge.kind;
        get("edge-note").value = edge.note;
        get("edge-form").editingEdge = edge;
        get("edge-form").querySelector("button").textContent = "保存关系";
        get("edge-note").focus();
      }, "button slim quiet");
      const remove = action("移除", () => {
        graph.edges = graph.edges.filter((item) => item !== edge);
        if (get("edge-form").editingEdge === edge) resetEdgeForm();
        changed();
        renderEdges();
      }, "button slim quiet danger");
      const actions = element("div", "", "toolbar-actions");
      actions.append(revise, remove);
      row.append(text, actions);
      return row;
    });
    get("edit-edge-list").replaceChildren(...rows);
  }

  function render() {
    renderIndex();
    renderNode();
    renderEdges();
    buttons();
  }

  async function showSource() {
    const page = sourceSelect.value;
    if (!page) {
      get("source-text").textContent = "所选页码不在导入范围内。";
      return;
    }
    get("source-text").textContent = "读取原文中…";
    try {
      const source = await api(editor.dataset.pages.replace(/\/0$/, "/" + page));
      if (sourceSelect.value === page) get("source-text").textContent = source.text;
    } catch (error) {
      if (sourceSelect.value === page) get("source-text").textContent = error.message;
    }
  }

  async function saveDraft() {
    if (!dirty) return;
    const result = await api(editor.dataset.draft, "PUT", { graph, revision });
    graph = result.graph;
    revision = result.revision;
    dirty = false;
    resetEdgeForm();
    render();
  }

  async function operate(operation) {
    if (!graph || busy) return;
    busy = true;
    buttons();
    fields.inert = true;
    nodeList.inert = true;
    get("edge-form").inert = true;
    get("edit-edge-list").inert = true;
    try {
      await operation();
    } catch (error) {
      message(error.message, true);
    } finally {
      fields.inert = false;
      nodeList.inert = false;
      get("edge-form").inert = false;
      get("edit-edge-list").inert = false;
      busy = false;
      buttons();
    }
  }

  function resetEdgeForm() {
    const form = get("edge-form");
    form.editingEdge = null;
    form.querySelector("button").textContent = "添加关系";
    get("edge-note").value = "";
  }

  sourceSelect.addEventListener("change", showSource);
  get("add-node").addEventListener("click", () => {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    const id = "u-" + [...bytes].map((value) => value.toString(16).padStart(2, "0")).join("");
    graph.nodes.push({ id, title: "", summary: "", evidence: [] });
    selected = id;
    changed();
    render();
    fields.querySelector("input")?.focus();
  });
  get("remove-node").addEventListener("click", () => {
    graph.nodes = graph.nodes.filter((item) => item.id !== selected);
    graph.edges = graph.edges.filter((item) => item.source !== selected && item.target !== selected);
    selected = graph.nodes[0]?.id;
    resetEdgeForm();
    changed();
    render();
  });
  get("edge-form").addEventListener("submit", (event) => {
    event.preventDefault();
    if (!graph || busy) return;
    const source = get("edge-source").value;
    const target = get("edge-target").value;
    const kind = get("edge-kind").value;
    const note = get("edge-note").value;
    if (!source || !target || source === target) {
      message("关系需要两个不同的知识点。", true);
      return;
    }
    const editing = event.currentTarget.editingEdge;
    const symmetric = ["对比", "相关"].includes(kind);
    if (graph.edges.some((edge) => edge !== editing && edge.kind === kind && (
      (edge.source === source && edge.target === target) ||
      (symmetric && edge.source === target && edge.target === source)
    ))) {
      message("这个关系已经存在。", true);
      return;
    }
    if (editing) Object.assign(editing, { source, target, kind, note });
    else graph.edges.push({ source, target, kind, note });
    resetEdgeForm();
    changed();
    message("");
    renderEdges();
  });
  save.addEventListener("click", () => operate(async () => {
    await saveDraft();
    message("草稿已保存。");
  }));
  publish.addEventListener("click", () => operate(async () => {
    await saveDraft();
    const result = await api(editor.dataset.publication, "POST", { action: "publish", revision });
    revision = result.revision;
    published = result.published;
    message("图谱已发布，读者现在可以在资料库查看。");
  }));
  withdraw.addEventListener("click", () => operate(async () => {
    if (dirty) {
      message("请先保存草稿，再撤回公开版。", true);
      return;
    }
    const result = await api(editor.dataset.publication, "POST", { action: "withdraw", revision });
    revision = result.revision;
    published = result.published;
    message("已撤回公开版。");
  }));
  window.addEventListener("beforeunload", (event) => {
    if (dirty) {
      event.preventDefault();
      event.returnValue = true;
    }
  });

  try {
    const response = await api(editor.dataset.draft);
    graph = response.graph;
    revision = response.revision;
    selected = graph.nodes[0]?.id;
    if (graph.warnings?.length) message(graph.warnings.join(" "));
    render();
    showSource();
  } catch (error) {
    message(error.message, true);
  }
}
