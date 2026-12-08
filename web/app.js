"use strict";

const get = (id) => document.getElementById(id);
const customer = get("customer");
const message = get("message");
const transcript = get("transcript");
const messageList = get("messages");
const orders = get("order-list");
const evidence = get("evidence-list");
const compareFirst = get("compare-first");
const compareSecond = get("compare-second");
const dateFormat = new Intl.DateTimeFormat("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
const toolNames = {
  list_orders: "核对本人订单",
  search_orders: "筛选历史订单",
  lookup: "查询订单与物流",
  policy: "查询售后政策",
  draft_ticket: "生成待确认草稿",
  draft_partial_return: "核算部分退货",
  progress: "查询工单进度",
  shipment_timeline: "查询物流与签收跟进",
  list_products: "查询商品目录",
  compare_products: "对比商品规格和政策",
  confirm: "提交确认回执",
};

let state = null;
let mode = null;
let busy = false;

function element(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function time(at) {
  const node = element("time", dateFormat.format(new Date(at)));
  node.dateTime = at;
  return node;
}

function error(text) {
  get("error").textContent = text;
  get("error").hidden = !text;
}

function renderMessage(entry) {
  const article = element("article", undefined, `message ${entry.role}${entry.failed ? " failed" : ""}`);
  const body = element("div", undefined, "message-main");
  if (entry.role === "agent") {
    const avatar = element("span", "售", "avatar");
    avatar.setAttribute("aria-hidden", "true");
    article.append(avatar);
  }
  if (entry.role !== "system") {
    const label = element("div", entry.role === "customer" ? "你" : "售后助手", "speaker");
    label.append(time(entry.at));
    body.append(label);
  }
  const bubble = element("div", undefined, "bubble");
  for (const part of entry.text.split(/(\*\*[^*]+\*\*)/g)) {
    if (part.startsWith("**") && part.endsWith("**")) bubble.append(element("strong", part.slice(2, -2)));
    else bubble.append(document.createTextNode(part));
  }
  body.append(bubble);
  article.append(body);
  return article;
}

function receiptText(tool, result) {
  if (result.error) return result.error;
  if (tool === "list_orders") return result.length ? result.map((order) => `${order.id} ${order.title}`).join("、") : "暂无可查询的订单";
  if (tool === "search_orders") {
    return result.length ? result.map((order) => [order.id, order.title, order.ordered_on,
      order.quantity == null ? "" : `购入 ${order.quantity} 件`].filter(Boolean).join(" · ")).join("；") : "暂无符合条件的订单";
  }
  if (tool === "list_products") return result.length ? result.map((item) => `${item.id} ${item.name}`).join("、") : "暂无商品目录";
  if (tool === "compare_products") return result.products.map((item) => `${item.name}（${item.source}）`).join("、");
  if (tool === "lookup") return [result.id, result.title, result.shipping || result.status || "暂无物流更新", result.carrier].filter(Boolean).join(" · ");
  if (tool === "policy") return `${result.version} · ${result.text}`;
  if (tool === "progress" || tool === "confirm") {
    return [result.order_id, result.id ? `工单 #${result.id}` : "", result.status, result.reason,
      result.quantity == null ? "" : `退 ${result.quantity} 件`].filter(Boolean).join(" · ");
  }
  if (tool === "draft_partial_return") return `${result.order_id} · 退 ${result.quantity} 件 · ${draftAmount(result.amount_cents)}`;
  if (tool === "shipment_timeline") {
    return [result.order_id, result.status, result.carrier, result.waybill, result.followup, result.dispute].filter(Boolean).join(" · ");
  }
  return [result.order_id, result.status].filter(Boolean).join(" · ");
}

function draftAmount(cents) {
  return cents == null ? "待人工核实" : `${(cents / 100).toFixed(2)} 元`;
}

function receiptNodes() {
  const nodes = [];
  for (const entry of [...state.timeline].reverse()) {
    const receipts = [...(entry.receipts || [])].reverse();
    for (const receipt of receipts) {
      const node = element("article", undefined, "receipt");
      node.dataset.tool = receipt.tool;
      const head = element("div", undefined, "receipt-head");
      head.append(element("strong", toolNames[receipt.tool] || receipt.tool), time(entry.at));
      node.append(head, element("p", receiptText(receipt.tool, receipt.result)));
      if (receipt.result.refund_amount) {
        const { refund_amount, refund_currency } = receipt.result;
        const currency = refund_currency === "CNY" ? "元" : refund_currency;
        node.append(element("p", `登记金额 ${refund_amount} ${currency}`, "receipt-change"));
      }
      if (entry.ticket_change) {
        const { before, after } = entry.ticket_change;
        node.append(element("p", `该订单工单数：提交前 ${before}，提交后 ${after}`, "receipt-change"));
      }
      nodes.push(node);
    }
  }
  return nodes.length ? nodes : [element("p", "查到订单或提交售后后，结果会显示在这里。", "empty")];
}

function orderNodes() {
  if (!state.orders.length) return [element("p", "当前客户暂无可查询的订单。", "empty")];
  return state.orders.map((order) => {
    const button = element("button", undefined, "order");
    button.type = "button";
    button.disabled = busy;
    button.setAttribute("aria-label", `选择订单 ${order.title} ${order.id}`);
    button.setAttribute("aria-pressed", String(order.id === state.selected_order));
    button.append(element("strong", order.title), element("span", order.id, "order-code"),
      element("span", order.status || "状态待核实", "order-status"));
    button.addEventListener("click", () => action("select", { order_id: order.id }));
    return button;
  });
}

function selectedDetails(order) {
  get("order-detail").hidden = !order;
  get("chat-selection").hidden = !order;
  get("chat-selection").textContent = order ? order.id : "";
  if (!order) return;
  const entries = state.timeline.flatMap((entry) => entry.receipts || []);
  const latest = entries.reverse().find((receipt) => receipt.tool === "lookup" && receipt.result.id === order.id);
  const shipment = state.shipment;
  const carrier = shipment ? shipment.carrier : latest?.result.carrier;
  const shipping = shipment?.status || (latest ? latest.result.shipping || "暂无物流更新" : "待查询");
  const detail = [element("dt", "物流"), element("dd", shipping)];
  if (carrier) detail.push(element("dt", "承运商"), element("dd", carrier));
  if (shipment?.waybill) detail.push(element("dt", "运单号"), element("dd", shipment.waybill));
  if (shipment?.followup) detail.push(element("dt", "跟进"), element("dd", shipment.followup));
  if (shipment?.dispute) detail.push(element("dt", "签收争议"), element("dd", shipment.dispute));
  get("shipping-detail").replaceChildren(...detail);
  get("shipment").hidden = !shipment;
  get("shipment-events").hidden = !shipment?.events.length;
  get("shipment-events").replaceChildren(...(shipment?.events || []).map((event) => {
    const row = element("li", event.status);
    const at = element("time", event.at.slice(0, 19).replace("T", " "));
    at.dateTime = event.at;
    row.append(at);
    return row;
  }));
  get("report-missing").hidden = !shipment?.can_report;
  get("confirm-received").hidden = !shipment?.can_confirm;
  const progress = entries.find((receipt) => ["progress", "confirm"].includes(receipt.tool) && receipt.result.order_id === order.id);
  const applications = progress ? progress.result.applications || [progress.result] : [];
  get("return-applications").replaceChildren(...applications.filter((item) => item.quantity != null).map((item) => {
    const node = element("div", undefined, "return-application");
    node.append(element("span", `申请 #${item.id} · ${item.quantity} 件 · ${item.status}`));
    if (["待人工复核", "已批准", "待资料核查"].includes(item.status)) {
      const withdraw = element("button", "撤销申请", "button subtle");
      withdraw.type = "button";
      withdraw.disabled = busy;
      withdraw.addEventListener("click", () => action("withdraw", { ticket_id: item.id }));
      node.append(withdraw);
    }
    return node;
  }));
}

function render(scroll = false) {
  for (const control of [customer, message, get("send"), get("progress"), get("retry"), get("confirm"), get("cancel"), get("write-request"),
    get("refresh-shipment"), get("report-missing"), get("confirm-received"),
    ...document.querySelectorAll("[data-message]")]) {
    control.disabled = busy || !state;
  }
  if (!state) return;
  customer.value = state.customer;
  get("chat-account").textContent = state.customer_name;
  if (mode) {
    get("mode").hidden = false;
    get("mode").textContent = mode === "live" ? "真实模型" : "离线演示";
  }
  orders.replaceChildren(...orderNodes());
  const updates = get("delivery-updates");
  updates.hidden = !state.delivery_updates.length;
  updates.replaceChildren(...state.delivery_updates.map((item) => element("li",
    [item.order_id, item.followup, item.dispute].filter(Boolean).join(" · "))));
  selectedDetails(state.orders.find((order) => order.id === state.selected_order));
  messageList.replaceChildren(...state.timeline.map(renderMessage));
  evidence.replaceChildren(...receiptNodes());
  renderComparison();
  const pending = state.draft;
  get("draft").hidden = !pending;
  get("partial-draft").hidden = !pending || pending.quantity == null;
  if (pending) {
    const order = state.orders.find((item) => pending.order_id === item.id);
    get("draft-order").textContent = order ? `${order.title}（${order.id}）` : pending.order_id;
    get("draft-reason").textContent = pending.reason;
    if (pending.quantity != null) {
      get("draft-line").textContent = pending.line_id || "待核对";
      get("draft-amount").textContent = draftAmount(pending.amount_cents);
      get("return-quantity").value = pending.quantity;
      get("return-quantity").disabled = busy;
      get("requote").disabled = true;
    }
  }
  get("retry-area").hidden = !state.can_retry;
  if (scroll) transcript.scrollTop = transcript.scrollHeight;
}

function renderComparison() {
  get("product-compare").hidden = state.catalog.length < 2;
  for (const select of [compareFirst, compareSecond]) {
    const current = select.value;
    const placeholder = element("option", "请选择");
    placeholder.value = "";
    select.replaceChildren(placeholder, ...state.catalog.map((item) => {
      const choice = element("option", item.name);
      choice.value = item.id;
      return choice;
    }));
    select.value = current || state.comparison?.products[select === compareFirst ? 0 : 1].id || "";
    select.disabled = busy;
  }
  compareButton();
  const results = get("comparison-results");
  results.replaceChildren();
  if (!state.comparison) return;
  const table = element("table");
  table.append(element("caption", "已查询的商品规格和政策", "sr-only"));
  const heading = table.createTHead().insertRow();
  for (const label of ["项目", ...state.comparison.products.map((item) => item.name)]) {
    const th = element("th", label);
    th.scope = "col";
    heading.append(th);
  }
  const fields = [
    ["目录价格", (item) => draftAmount(item.price_cents)],
    ["容量", (item) => item.capacity_l == null ? "待核实" : `${item.capacity_l} 升`],
    ["重量", (item) => item.weight_g == null ? "待核实" : `${item.weight_g} 克`],
    ["规格来源", (item) => item.source],
    ["退货政策", (item) => item.policy || "待核实"],
    ["政策来源", (item) => item.policy_source || "待核实"],
  ];
  const body = table.createTBody();
  for (const [label, field] of fields) {
    const row = body.insertRow();
    const head = element("th", label);
    head.scope = "row";
    row.append(head, ...state.comparison.products.map((item) => element("td", field(item))));
  }
  results.append(table);
}

function compareButton() {
  get("compare-submit").disabled = busy || !compareFirst.value || !compareSecond.value || compareFirst.value === compareSecond.value;
}

async function request(path, value) {
  const options = value ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value) } : {};
  const response = await fetch(path, options);
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || "操作未完成，请重试。");
  state = payload.state;
  if (payload.mode) mode = payload.mode;
}

async function action(name, values = {}, path = "/api/action") {
  if (busy || !state) return;
  busy = true;
  error("");
  const waiting = get("waiting");
  waiting.hidden = name !== "send" && name !== "retry";
  render(!waiting.hidden);
  try {
    const previousComparison = JSON.stringify(state.comparison);
    await request(path, { session: state.session, action: name, ...values });
    if (state.comparison && JSON.stringify(state.comparison) !== previousComparison) {
      [compareFirst.value, compareSecond.value] = state.comparison.products.map((item) => item.id);
      get("product-compare").open = true;
    }
    if (name === "send" || name === "switch") message.value = "";
  } catch (failure) {
    error(failure instanceof TypeError ? "无法连接售后服务，请刷新页面重试。" : failure.message);
  } finally {
    busy = false;
    waiting.hidden = true;
    render(true);
    if (name === "send" || name === "retry") message.focus();
  }
}

get("compose").addEventListener("submit", (event) => {
  event.preventDefault();
  if (message.value.trim()) action("send", { message: message.value.trim() });
  else message.focus();
});
message.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    get("compose").requestSubmit();
  }
});
document.querySelectorAll("[data-message]").forEach((button) => {
  button.addEventListener("click", () => action("send", { message: button.dataset.message }));
});
get("write-request").addEventListener("click", () => {
  const order = state.orders.find((item) => item.id === state.selected_order);
  message.value = order ? `我要为 ${order.id} 申请售后，原因是` : "我想申请售后，原因是";
  message.focus();
});
get("retry").addEventListener("click", () => action("retry"));
for (const control of [compareFirst, compareSecond]) control.addEventListener("change", compareButton);
get("compare-form").addEventListener("submit", (event) => {
  event.preventDefault();
  action("compare_products", { first: compareFirst.value, second: compareSecond.value });
});
get("progress").addEventListener("click", () => action("progress", { order_id: state.selected_order }));
for (const [id, name] of [["refresh-shipment", "refresh_shipment"], ["report-missing", "report_missing"],
  ["confirm-received", "confirm_received"]]) {
  get(id).addEventListener("click", () => action(name, { order_id: state.selected_order }));
}
get("confirm").addEventListener("click", () => action("confirm", { draft_id: state.draft.id }));
get("cancel").addEventListener("click", () => action("cancel", { draft_id: state.draft.id }));
get("return-quantity").addEventListener("input", () => {
  const input = get("return-quantity");
  const changed = input.valueAsNumber !== state.draft.quantity;
  get("confirm").disabled = changed;
  get("requote").disabled = !changed || !input.checkValidity() || !Number.isInteger(input.valueAsNumber);
});
get("requote").addEventListener("click", () => action("revise_partial", {
  draft_id: state.draft.id, quantity: get("return-quantity").valueAsNumber,
}));
customer.addEventListener("change", () => action("switch", { customer: customer.value }, "/api/session"));

render();
request("/api/state").then(() => render(true)).catch(() => error("无法加载会话，请刷新页面重试。"));
