"use strict";

const $ = (id) => document.getElementById(id);
const money = (cents) => (cents / 100).toFixed(2);
const toolNames = {classify_buyer_query: "DeepSeek 已识别查询", list_orders: "已获取本人订单列表",
  lookup: "已核对本人订单", draft_partial_return: "已生成待确认草稿", shipment_timeline: "已核查物流",
  progress: "已查询工单", confirm: "已确认提交", cancel: "已取消草稿", buyer_profile: "已查询当前买家资料",
  recommend_products: "已按需求筛选、比较商品", return_notice: "已登记退换货意愿",
  return_submitted: "已确认退换货申请", return_progress: "已查询本人退换货进度"};
const staffPanel = new URLSearchParams(location.search).get("panel") === "staff";
let state = null;
let guestMessages = [];
let pendingBuyerQuery = null;
let pendingNoticeToken = null;
let pendingOffer = [];
let offerProduct = null;
let shoppingContext = null;
let catalogueTopic = false;
let selectedCustomer = null;
let busy = false;
let catalogueProducts = null;
let cataloguePage = 0;
const cataloguePageSize = 8;

function element(tag, value, className) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.textContent = value;
  return node;
}

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  };
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "操作未完成，请重试。");
  return data;
}

function drawMessages(target, list, welcome) {
  target.replaceChildren();
  if (!list.length) {
    target.append(element("p", welcome));
    return;
  }
  for (const item of list) {
    const bubble = element("div", "", "bubble " + item.role);
    const name = item.role === "buyer" ? "买家" : "售后助手";
    bubble.append(element("strong", item.order_id ? name + " · " + item.order_id : name), document.createTextNode(item.message));
    target.append(bubble);
  }
  target.scrollTop = target.scrollHeight;
}

function dataList(pairs) {
  const list = document.createElement("dl");
  for (const [label, value] of pairs) {
    list.append(element("dt", label), element("dd", value));
  }
  return list;
}

const beijing = (value) => value ? value.slice(5, 16).replace("T", " ") + " 北京时间" : "—";

function renderGoal(goal) {
  $("shopping-goal").hidden = !goal;
  if (!goal) {
    $("goal-content").replaceChildren();
    $("goal-buttons").replaceChildren();
    return;
  }
  $("goal-status").textContent = goal.label;
  const detail = dataList([
    ["商品", "保温杯"], ["用途", goal.purpose === "gift" ? "送礼" : "自用"],
    ["预算", goal.budget === null ? "待补充" : "¥" + money(goal.budget)],
    ["最晚收货", beijing(goal.deadline)], ["下次检查", beijing(goal.next_check)],
    ...(goal.order_id ? [["模拟订单", goal.order_id], ["物流", goal.shipment?.status || "待更新"]] : []),
  ]);
  const content = $("goal-content");
  content.replaceChildren(detail);
  if (goal.stop_reason) content.append(element("p", goal.stop_reason));
  if (goal.recommendation || goal.preferences.length) {
    const basis = document.createElement("details");
    basis.append(element("summary", "推荐依据与偏好"));
    for (const pref of goal.preferences) {
      basis.append(element("p", `仅自用 · 「${pref.quote}」 · 证据 #${pref.id} · ${beijing(pref.effective_at)}`));
    }
    if (goal.recommendation) basis.append(element("p", goal.recommendation.text));
    content.append(basis);
  }
  const controls = $("goal-buttons");
  controls.replaceChildren();
  const control = (label, action, style = "outline") => {
    const button = element("button", label, style);
    button.addEventListener("click", action);
    controls.append(button);
  };
  const send = (action, extras = {}) => buyerAction("/api/goal", {goal_id: goal.id, action, ...extras});
  for (const task of goal.tasks) {
    content.append(element("p", `${task.kind === "dispute" ? "签收核查" : "物流核查"} #${task.id} · ${task.status}`));
    if (task.resolution) content.append(element("p", task.resolution));
    if (task.status === "待买家确认取回") control("确认已取回", () => send("confirm_receipt"), "primary");
  }
  if (goal.status === "planning") {
    if (goal.confirmation) {
      const order = goal.confirmation;
      content.append(element("p", `${order.shop} · ${order.sku} × ${order.quantity} · 总价 ¥${money(order.total_cents)}`, "goal-confirm"));
      control("确认模拟购买", () => send("confirm", {token: order.token}), "primary");
    } else {
      for (const sku of (goal.recommendation?.skus || []).slice(0, 2)) {
        control("选择 " + sku, () => buyerAction("/api/ask", {message: "选 " + sku}));
      }
    }
    control("修改条件", () => { $("question").value = "预算改为"; $("question").focus(); });
    control("重新比较", () => send("recheck"));
  }
  if (goal.status === "paused") control("恢复跟进", () => send("resume"));
  if (["planning", "watching", "dispute"].includes(goal.status)) control("暂停跟进", () => send("pause"));
  if (["planning", "watching", "dispute", "paused"].includes(goal.status)) control("停止跟进", () => send("cancel"));
  const cancellation = goal.order_cancellation;
  if (goal.can_cancel_order && cancellation?.token) {
    content.append(element("p", `取消 ${goal.order_id} · 申请模拟退款 ¥${money(cancellation.amount_cents)}，由财务复核`, "goal-confirm"));
    control("确认取消订单", () => send("confirm_order_cancel", {token: cancellation.token}), "primary");
    control("保留订单", () => send("dismiss_order_cancel", {token: cancellation.token}));
  } else if (goal.can_cancel_order) {
    control("取消订单", () => send("prepare_order_cancel"));
  }
  if (cancellation?.ticket_id) {
    content.append(element("p", `退款申请 #${cancellation.ticket_id} · ${cancellation.status}` +
      (cancellation.refunded ? ` · ¥${cancellation.refunded}` : "")));
  }
  if (goal.order_id) {
    control(cancellation?.ticket_id ? "刷新退款进度" : "刷新跟进进度", () => buyerAction("/api/state"));
  }
}

function render() {
  const staff = staffPanel && state?.role === "staff";
  const bound = !staffPanel && state?.role === "buyer";
  $("login-view").hidden = !staffPanel || staff;
  $("buyer-view").hidden = staffPanel || !state;
  $("staff-view").hidden = !staff;
  $("staff-link").hidden = staffPanel;
  $("buyer-link").hidden = !staffPanel;
  $("current-id").textContent = staff || bound ? state.id : "";
  $("sign-out").hidden = !staff;
  $("show-buyer-login").hidden = staffPanel || bound;
  $("switch-buyer").hidden = !bound;
  if (bound) $("open-returns").setAttribute("aria-haspopup", "dialog");
  else $("open-returns").removeAttribute("aria-haspopup");
  if (bound && state.large_text) {
    document.documentElement.classList.add("large-text");
    $("large-text").setAttribute("aria-pressed", "true");
  }
  $("show-goal-tasks").hidden = !state?.goal_available;
  for (const id of ["show-recent", "show-promotions"]) {
    $(id).hidden = !state?.calendar;
  }
  $("show-products").hidden = !state?.specs;
  $("show-shipping").hidden = !state?.shipping;
  if (!staffPanel && state) {
    renderGoal(state.goal);
    $("buyer-intro").textContent = bound ? "已登录买家账号。可查询本人订单或办理退换货。"
      : "可以问商品、优惠券、配送和通用退换政策。办理本人订单前请登录。";
    $("question").placeholder = bound ? "例如 查我的订单，或推荐一部大容量手机" : "例如 想买一部手机，存储大、价格低";
    $("buyer-mode").textContent = bound && state.live ? "DeepSeek · " : "";
    $("selected-order").textContent = bound ? (state.selected ? "当前订单 " + state.selected : "等待选择订单") : "访客";
    drawMessages($("buyer-messages"), bound ? [...guestMessages, ...state.messages] : guestMessages,
      "告诉我想买什么、预算和看重的规格，我可以帮您挑。也可以问「查看我的订单」。");
    const suggestions = state.suggested_skus || [];
    $("shopping-actions").hidden = !suggestions.length;
    $("shopping-actions").replaceChildren(...suggestions.map((sku) => {
      const button = element("button", `问 ${sku} 的优惠券`, "outline");
      button.addEventListener("click", () => buyerAction("/api/ask", {message: `${sku} 有优惠券吗？`}));
      return button;
    }));
    const receipts = state.receipts || [];
    $("buyer-receipts").hidden = !receipts.length;
    $("receipt-items").replaceChildren(...receipts.map((receipt) => element("li", [toolNames[receipt.tool],
      receipt.order_id, receipt.ticket_id ? "工单 #" + receipt.ticket_id : null].filter(Boolean).join("　"))));
    const choices = state.choices || [];
    $("order-choices").hidden = !choices.length;
    $("order-options").replaceChildren(...choices.map((order) => {
      const option = element("button", order.title, "outline");
      option.append(element("small", [order.id, order.product_id, order.ordered_at.slice(0, 10), order.status].join("　")));
      option.addEventListener("click", () => buyerAction("/api/ask", {message: order.id}));
      return option;
    }));
    $("draft").hidden = !state.draft;
    if (state.draft) {
      $("draft-detail").textContent = state.draft.order_id + "　" + state.draft.quantity + " 件　" + state.draft.reason;
    }
  }
}

function searchText(text) {
  return String(text ?? "").normalize("NFKC").toLowerCase().replace(/[\s-]+/g, "");
}

function catalogueCard(product) {
  const card = element("li", "", "catalogue-item");
  card.append(element("h3", product.title), element("p", [product.product_id, product.category, product.kind].filter(Boolean).join(" · ")));
  const parameters = Object.entries(product.attributes);
  if (parameters.length) {
    const details = document.createElement("dl");
    for (const [label, value] of parameters) {
      details.append(element("dt", label), element("dd", value));
    }
    card.append(details);
  } else {
    card.append(element("p", "暂无规格资料"));
  }
  const ask = element("button", "用此 SKU 提问", "outline");
  ask.addEventListener("click", () => {
    const question = $("question");
    const prefix = state?.role === "buyer" ? "公开商品 " : "";
    $("buyer-catalogue").close();
    question.value = prefix + product.product_id + " ";
    question.focus();
  });
  card.append(ask);
  return card;
}

function renderCatalogue() {
  if (!catalogueProducts) return;
  const term = searchText($("catalogue-search").value);
  const category = $("catalogue-category").value;
  const products = catalogueProducts.filter((item) => (!category || item.category === category) &&
    [item.product_id, item.title, item.category, item.kind, ...Object.values(item.attributes)].some((field) => searchText(field).includes(term)));
  const pages = Math.max(1, Math.ceil(products.length / cataloguePageSize));
  const offset = cataloguePage * cataloguePageSize;
  $("catalogue-count").textContent = products.length ? `找到 ${products.length} 个商品规格` : "没有找到匹配的商品。试试商品名或 SKU。";
  $("catalogue-products").replaceChildren(...products.slice(offset, offset + cataloguePageSize).map(catalogueCard));
  $("catalogue-products").scrollTop = 0;
  $("catalogue-pages").hidden = pages <= 1;
  $("catalogue-page").textContent = `第 ${cataloguePage + 1} / ${pages} 页`;
  $("catalogue-previous").disabled = cataloguePage === 0;
  $("catalogue-next").disabled = cataloguePage + 1 >= pages;
}

async function openCatalogue() {
  const dialogue = $("buyer-catalogue");
  dialogue.showModal();
  if (catalogueProducts) return;
  $("catalogue-count").textContent = "正在读取商品目录…";
  $("catalogue-error").textContent = "";
  try {
    const {products} = await api("/api/catalogue");
    catalogueProducts = products;
    for (const category of [...new Set(products.map((item) => item.category))].sort()) {
      $("catalogue-category").add(new Option(category, category));
    }
    renderCatalogue();
  } catch (error) {
    $("catalogue-count").textContent = "";
    $("catalogue-error").textContent = "暂时无法读取商品目录。关闭后可重新打开。";
  }
}

function cells(body, rows) {
  body.replaceChildren();
  for (const values of rows) {
    const tr = document.createElement("tr");
    for (const value of values) {
      const td = document.createElement("td");
      td.append(value instanceof Node ? value : document.createTextNode(value));
      tr.append(td);
    }
    body.append(tr);
  }
}

function ruleDetails(order) {
  const detail = document.createElement("details");
  detail.append(element("summary", "查看退换要求"),
    element("p", "签收后 " + order.days + " 天内提交核查"),
    element("p", "退货：" + order.return_terms),
    element("p", "换货：" + order.exchange_terms));
  return detail;
}

async function customerDetail(id) {
  selectedCustomer = id;
  const value = await api("/api/staff/detail?customer=" + encodeURIComponent(id));
  if (id !== selectedCustomer || state?.role !== "staff") return;
  for (const button of $("customer-list").children) {
    button.setAttribute("aria-pressed", String(button.dataset.customer === id));
  }
  const profile = value.profile;
  $("profile-title").textContent = profile.display_name + " · " + profile.customer;
  $("profile").replaceChildren();
  for (const [label, item] of [["年龄", profile.age + " 岁"], ["收货地址", profile.address], ["注册日期", profile.registered_on]]) {
    $("profile").append(element("dt", label), element("dd", item));
  }
  if (profile.province) $("profile").append(element("dt", "收货省份"), element("dd", profile.province));
  cells($("staff-orders"), value.orders.map((order) => [
    order.id + "\n" + order.ordered_at.slice(0, 10) + "\n" + order.status,
    order.title + "\n" + order.product_id + " · " + order.category + " · " + order.quantity + " 件",
    "¥" + money(order.unit_cents) + "\n" + (order.paid === null ? "订单金额待定" : "订单 ¥" + order.paid),
    order.carrier + "\n" + order.waybill,
    ruleDetails(order),
  ]));
  $("staff-tickets").replaceChildren(...(value.tickets.length ? value.tickets.map(
    (item) => element("li", "#" + item.id + " · " + item.order_id + " · " + item.status + " · " + item.reason)
  ) : [element("li", "暂无售后工单")]));
  drawMessages($("staff-messages"), value.messages, "该买家暂无对话。");
}

async function staffCustomers() {
  const {customers} = await api("/api/staff/customers");
  if (state?.role !== "staff") return;
  $("customer-list").replaceChildren();
  for (const item of customers) {
    const button = element("button", item.display_name + "　" + item.customer + "　" + item.order_count + " 笔", "outline");
    button.dataset.customer = item.customer;
    button.setAttribute("aria-pressed", "false");
    button.addEventListener("click", () => staffTask(() => customerDetail(item.customer)));
    $("customer-list").append(button);
  }
  if (customers.length) await customerDetail(customers[0].customer);
}

async function staffTask(action) {
  $("staff-error").textContent = "";
  try {
    await action();
  } catch (error) {
    $("staff-error").textContent = error.message;
  }
}

function drawGoalTasks(tasks) {
  const target = $("goal-task-list");
  target.replaceChildren();
  if (!tasks.length) target.append(element("p", "暂无配送核查。"));
  for (const task of tasks) {
    const article = element("article", "", "goal-task");
    article.append(element("h3", `#${task.id} · ${task.status}`), dataList([
      ["订单", task.order_id], ["买家", task.customer], ["客户诉求", task.request],
      ["已核对事实", task.facts], ["待查问题", task.question],
      ...(task.assignee ? [["认领客服", task.assignee]] : []),
      ...(task.resolution ? [["处理结论", task.resolution]] : []),
    ]));
    const update = (action, result) => staffTask(async () => {
      const response = await api("/api/staff/goal-task", {id: task.id, action, result});
      if (state?.role === "staff") drawGoalTasks(response.tasks);
    });
    if (task.kind === "dispute" && task.status === "待认领") {
      const button = element("button", "认领核查", "outline");
      button.addEventListener("click", () => update("claim"));
      article.append(button);
    }
    if (task.status === "人工核查中" && task.assignee === state.id) {
      const form = document.createElement("form");
      const label = element("label", "对买家可见的结论");
      const input = document.createElement("input");
      input.required = true;
      input.maxLength = 400;
      label.append(input);
      form.append(label, element("button", "保存结论", "primary"));
      form.addEventListener("submit", (event) => { event.preventDefault(); update("resolve", input.value); });
      article.append(form);
    }
    target.append(article);
  }
}

function renderReturnCases(target, cases, staff = false) {
  target.replaceChildren();
  if (!cases.length) target.append(element("p", "暂无退换货申请。"));
  for (const item of cases) {
    const card = element("article", "", "return-case");
    card.append(element("h4", `#${item.id} · ${item.title} · ${item.label}`));
    card.append(dataList([
      ["订单", item.order_id], ["数量", String(item.quantity)],
      ["首次申请", beijing(item.notified_at)],
      ["政策版本", item.policy_version || "待核实"], ["下一步", item.reason],
      ...(item.address ? [["退回地址", item.address], ["退货联系人", item.contact], ["联系方式", item.phone]] : []),
      ...(item.return_waybill ? [["退回运单", item.return_waybill]] : []),
      ...(item.replacement_waybill ? [["补寄运单", item.replacement_waybill]] : []),
      ...(item.ticket_id ? [["财务申请", "#" + item.ticket_id]] : []),
      ...(item.refunded ? [["已登记金额", "¥" + item.refunded]] : []),
      ...(item.description ? [["问题", item.description]] : []),
      ...(item.evidence ? [["凭证", item.evidence]] : []),
      ...(item.special ? [["寄回需求", item.special]] : []),
    ]));
    const field = (label, button, action, required = true) => {
      const form = document.createElement("form");
      const text = element("label", label);
      const input = document.createElement("input");
      input.required = required;
      input.maxLength = action === "ship" ? 60 : 400;
      text.append(input);
      const submit = element("button", button, "outline");
      form.append(text, submit);
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        submit.disabled = true;
        try {
          await updateReturn(cases, item, action, input.value, staff);
        } finally {
          submit.disabled = false;
        }
      });
      card.append(form);
    };
    if (staff && ["review", "manual"].includes(item.status)) {
      field("商家核实依据", "确认寄回信息", "approve", item.status === "manual");
    }
    if (!staff) {
      if (item.status === "send") field("退回运单号", "登记运单", "ship");
      if (item.status === "replacement") {
        const button = element("button", "确认收到补寄", "primary");
        button.type = "button";
        button.addEventListener("click", () => updateReturn(cases, item, "confirm_replacement", ""));
        card.append(button);
      }
      if (["manual", "transit", "inspection", "payment_missing"].includes(item.status)) {
        field("给客服的补充说明", "提交说明", "note");
      }
      if (item.basis === "quality" && item.status !== "closed" && !item.refunded) {
        const form = document.createElement("form");
        const label = element("label", "添加照片、视频或 PDF 凭证（8 MB 以内）");
        const input = document.createElement("input");
        input.type = "file";
        input.accept = "image/jpeg,image/png,image/webp,video/mp4,video/webm,application/pdf";
        input.required = true;
        label.append(input);
        const submit = element("button", "上传凭证", "outline");
        form.append(label, submit);
        form.addEventListener("submit", async (event) => {
          event.preventDefault();
          submit.disabled = true;
          $("return-error").textContent = "";
          const file = input.files[0];
          try {
            const response = await fetch("/api/returns/evidence?" + new URLSearchParams({case: item.id, name: file.name}),
              {method: "POST", headers: {"Content-Type": file.type}, body: file});
            if (!response.ok) throw new Error((await response.json()).error);
            renderReturnCases(target, (await api("/api/returns")).cases);
          } catch (error) {
            $("return-error").textContent = error.message;
          } finally {
            submit.disabled = false;
          }
        });
        card.append(form);
      }
    }
    for (const file of item.files || []) {
      const link = element("a", file.name);
      link.href = `/api/${staff ? "staff/" : ""}returns/evidence?file=${file.id}`;
      const entry = element("p", "凭证 ");
      entry.append(link);
      card.append(entry);
    }
    const details = document.createElement("details");
    details.append(element("summary", "处理记录"));
    const labels = {ship: "已登记退回运单", approve: "商家确认", received: "仓库登记收货", accept: "仓库验收通过",
      reject: "仓库提交验收争议", resend: "仓库已补寄", note: "已补充说明", recheck_payment: "财务复核实付",
      confirm_replacement: "买家确认收到补寄"};
    for (const entry of item.events) {
      details.append(element("p", `${beijing(entry.recorded_at)} · ${labels[entry.action] || entry.action}` +
        (entry.note ? ` · ${entry.note}` : "")));
    }
    card.append(details);
    target.append(card);
  }
}

async function updateReturn(cases, item, action, value, staff = false) {
  const error = $(staff ? "staff-error" : "return-error");
  error.textContent = "";
  const endpoint = staff ? "/api/staff/returns" : "/api/returns";
  try {
    const {case: updated} = await api(endpoint, {id: item.id, event_key: crypto.randomUUID(), action, reason: value, value});
    renderReturnCases($(staff ? "staff-return-list" : "return-cases"),
      cases.map((entry) => entry.id === item.id ? updated : entry), staff);
  } catch (exc) {
    error.textContent = exc.message;
  }
}

let returnLines = [];
let returnRequestId = null;

function showReturnLine() {
  const line = returnLines.find((value) => value.line_id === $("return-line").value);
  $("return-line-summary").textContent = line
    ? `实际收货 ${line.receipt_state === "confirmed" ? beijing(line.received_at) : "待核实"} · 政策 ${line.version || "待核实"}`
    : "先选择本人订单，再核对商品行。";
  if (line) $("return-quantity").max = line.quantity;
}

async function loadReturnLines() {
  const value = $("return-order").value.trim();
  const select = $("return-line");
  select.replaceChildren(new Option("请选择商品行", ""));
  returnLines = [];
  showReturnLine();
  $("return-error").textContent = "";
  if (!value) return;
  try {
    const response = await api("/api/returns?order=" + encodeURIComponent(value.toUpperCase()));
    if (value !== $("return-order").value.trim()) return;
    returnLines = response.lines;
    for (const line of returnLines) {
      select.add(new Option(`${line.title} · ${line.sku} · 已购 ${line.quantity} 件`, line.line_id));
    }
    if (returnLines.length === 1) select.value = returnLines[0].line_id;
    showReturnLine();
  } catch (error) {
    $("return-error").textContent = error.message;
  }
}

function returnFields() {
  const quality = $("return-basis").value === "quality";
  $("return-description-field").hidden = !quality;
  $("return-evidence-field").hidden = !quality;
  $("return-condition-field").hidden = quality;
  $("return-target-field").hidden = $("return-kind").value !== "exchange";
  $("return-target").required = !$("return-target-field").hidden;
}

async function openReturnDesk() {
  $("return-error").textContent = "";
  $("return-form").reset();
  returnRequestId = crypto.randomUUID();
  $("return-kind").value = state.return_intent?.kind || "return";
  $("return-order").value = state.return_intent?.order_hint || state.selected || "";
  $("return-special").value = state.return_intent?.special || "";
  returnFields();
  $("return-desk").showModal();
  try {
    const {orders, cases} = await api("/api/returns");
    $("return-orders").replaceChildren(...orders.map((item) => new Option(item.title, item.id)));
    renderReturnCases($("return-cases"), cases);
    await loadReturnLines();
  } catch (error) {
    $("return-error").textContent = error.message;
  }
}

$("open-returns").addEventListener("click", () => {
  if (state?.role === "buyer") openReturnDesk();
  else buyerAction("/api/ask", {message: "退换货政策"});
});
$("return-order").addEventListener("change", loadReturnLines);
$("return-line").addEventListener("change", showReturnLine);
$("return-kind").addEventListener("change", returnFields);
$("return-basis").addEventListener("change", returnFields);
$("return-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const submit = event.submitter;
  submit.disabled = true;
  $("return-error").textContent = "";
  try {
    const {state: updated} = await api("/api/returns", {action: "submit", request_id: returnRequestId,
      order: $("return-order").value.trim().toUpperCase(), line: $("return-line").value,
      quantity: Number($("return-quantity").value), kind: $("return-kind").value, basis: $("return-basis").value,
      condition_ok: $("return-condition").checked, description: $("return-description").value,
      evidence: $("return-evidence").value, special: $("return-special").value, target_sku: $("return-target").value});
    state = updated;
    render();
    renderReturnCases($("return-cases"), (await api("/api/returns")).cases);
    returnRequestId = crypto.randomUUID();
  } catch (error) {
    $("return-error").textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});

async function staffTab(tab) {
  for (const name of ["buyers", "policies", "products", "shipping", "recent", "promotions", "goal-tasks", "return-cases"]) {
    $("show-" + name).setAttribute("aria-pressed", String(name === tab));
    $("staff-" + name).hidden = name !== tab;
  }
  if (tab === "goal-tasks") {
    const reply = await api("/api/staff/goal-tasks");
    if (state?.role === "staff") drawGoalTasks(reply.tasks);
  }
  if (tab === "return-cases") {
    const result = await api("/api/staff/returns");
    if (state?.role === "staff") {
      renderReturnCases($("staff-return-list"), result.cases, true);
      const m = result.metrics;
      $("staff-return-metrics").textContent =
        `合格申请受理 ${m.eligible.accepted}/${m.eligible.total} · 主动接受换货建议 ${m.alternatives.accepted}/${m.alternatives.offered} · ` +
        `买家操作 ${m.buyer_actions.count} 次 / ${m.buyer_actions.cases} 单 · 投诉订单 ${m.complaints.orders_with_complaints}/${m.complaints.orders} · 再申请 ${m.reapplications.count}/${m.reapplications.cases}`;
    }
  }
  if (tab === "policies") {
    const reply = await api("/api/staff/policies");
    if (state?.role !== "staff") return;
    cells($("policy-rows"), reply.policies.map((rule) => [
      rule.category, rule.title + "\n" + rule.product_id, "签收后 " + rule.days + " 天", rule.return_terms, rule.exchange_terms,
    ]));
  }
  if (tab === "products") {
    const reply = await api("/api/staff/products");
    if (state?.role !== "staff") return;
    $("product-summary").textContent = `${reply.products.length} 个商品编号。参数为模拟值。`;
    cells($("product-rows"), reply.products.map((item) => [
      item.product_id, item.title, item.category, item.kind,
      Object.entries(item.attributes).map(([label, value]) => label + "：" + value).join("\n"),
    ]));
  }
  if (tab === "shipping") {
    const reply = await api("/api/staff/shipping");
    if (state?.role !== "staff") return;
    $("shipping-summary").textContent = `从${reply.origin}发货。运费和时效均为模拟值。`;
    cells($("shipping-rows"), reply.rules.map((rule) => [
      rule.province, rule.fee_cents ? "不包邮" : "包邮", "¥" + money(rule.fee_cents),
      rule.min_days + "–" + rule.max_days + " 个自然日",
    ]));
  }
  if (tab === "recent") {
    const reply = await api("/api/staff/recent");
    if (state?.role !== "staff") return;
    const delivered = reply.orders.filter((order) => order.arrival === "已到货").length;
    $("recent-summary").textContent = `${reply.calendar.from_date} 至 ${reply.calendar.as_of}，共 ${reply.orders.length} 笔，已到货 ${delivered} 笔，未到货 ${reply.orders.length - delivered} 笔。`;
    const nodes = new Map();
    for (const row of reply.nodes) {
      if (!nodes.has(row.order_id)) nodes.set(row.order_id, []);
      nodes.get(row.order_id).push(row);
    }
    cells($("recent-rows"), reply.orders.map((order) => {
      const route = document.createElement("details");
      route.append(element("summary", order.carrier + " " + order.waybill));
      for (const node of nodes.get(order.id) || []) {
        route.append(element("p", node.happened_at.slice(5, 16).replace("T", " ") + " " + node.label + " " + node.location));
      }
      return [order.id + "\n" + order.customer, order.title + "\n" + order.category,
        order.ordered_at.slice(0, 16).replace("T", " "), order.arrival, route];
    }));
  }
  if (tab === "promotions") {
    const period = $("offer-period").value;
    const reply = await api("/api/staff/promotions?period=" + period);
    if (state?.role !== "staff" || $("offer-period").value !== period) return;
    const products = new Set(reply.offers.map((row) => row.product_id)).size;
    $("promotion-summary").textContent = `${products} 个商品，${reply.offers.length} 条模拟优惠价记录。`;
    cells($("promotion-rows"), reply.offers.map((row) => [
      row.product_id + "\n" + row.title, row.category, row.from_date + " 至 " + row.through_date,
      "¥" + money(row.reference_cents), "¥" + money(row.price_cents),
    ]));
  }
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const submit = event.submitter;
  submit.disabled = true;
  $("login-error").textContent = "";
  try {
    state = (await api("/api/login", {id: $("login-id").value, password: $("login-password").value, role: "staff"})).state;
    $("login-password").value = "";
    render();
    await staffTask(async () => { await staffTab("buyers"); await staffCustomers(); });
  } catch (error) {
    $("login-error").textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});

$("sign-out").addEventListener("click", async () => {
  try {
    state = (await api("/api/logout", {})).state;
    $("sign-out").disabled = true;
    $("login-id").value = "";
    $("login-password").value = "";
    $("buyer-messages").replaceChildren();
    $("staff-orders").replaceChildren();
    $("staff-messages").replaceChildren();
    $("staff-tickets").replaceChildren();
    $("profile").replaceChildren();
    $("profile-title").textContent = "买家资料";
    $("customer-list").replaceChildren();
    $("policy-rows").replaceChildren();
    $("product-rows").replaceChildren();
    $("shipping-rows").replaceChildren();
    $("recent-rows").replaceChildren();
    $("promotion-rows").replaceChildren();
    $("goal-task-list").replaceChildren();
    render();
  } catch (error) {
    $(state?.role === "staff" ? "staff-error" : "buyer-error").textContent = error.message;
  } finally {
    $("sign-out").disabled = false;
  }
});

async function buyerAction(path, payload) {
  if (busy) return;
  busy = true;
  const question = $("question");
  const buttons = $("buyer-view").querySelectorAll("button");
  question.disabled = true;
  buttons.forEach((button) => { button.disabled = true; });
  $("buyer-error").textContent = "";
  try {
    const request = path === "/api/ask" && state?.role === "guest"
      ? {...payload, pending_query: pendingBuyerQuery, pending_offer: pendingOffer, offer_product: offerProduct,
        shopping_context: shoppingContext, catalogue_topic: catalogueTopic} : payload;
    const value = await api(path, request);
    if (value.state.role === "guest") {
      if (path === "/api/logout" || state?.role === "buyer") {
        guestMessages = [];
        pendingBuyerQuery = null;
        pendingNoticeToken = null;
        pendingOffer = [];
        offerProduct = null;
        shoppingContext = null;
        catalogueTopic = false;
      } else if (value.state.awaiting_buyer !== undefined) {
        if (value.state.awaiting_buyer) {
          const next = value.state.next_question;
          if (next || !value.state.buyer_hint) {
            if ((next || payload.message) !== pendingBuyerQuery) pendingNoticeToken = null;
            pendingBuyerQuery = next || payload.message;
          }
          if (value.state.notice_token) pendingNoticeToken = value.state.notice_token;
        } else {
          pendingBuyerQuery = null;
          pendingNoticeToken = null;
        }
        if (value.state.pending_offer !== undefined) pendingOffer = value.state.pending_offer;
        if (value.state.offer_product !== undefined) offerProduct = value.state.offer_product;
        if (typeof value.state.catalogue_topic === "boolean") {
          catalogueTopic = value.state.catalogue_topic;
          if (catalogueTopic) shoppingContext = null;
        }
        if (value.state.shopping_context) shoppingContext = value.state.shopping_context;
      }
      guestMessages = [...guestMessages, ...value.state.messages].slice(-100);
    } else if (value.state.role === "buyer") {
      if (value.resumed) {
        const index = guestMessages.findLastIndex((item) => item.role === "buyer" && item.message === pendingBuyerQuery);
        if (index >= 0) guestMessages.splice(index, 2);
      }
      pendingBuyerQuery = null;
      pendingNoticeToken = null;
      pendingOffer = [];
      offerProduct = null;
      shoppingContext = null;
      catalogueTopic = false;
    }
    state = value.state;
    render();
    if (state.buyer_hint) showBuyerLogin(state.buyer_hint);
    if (path === "/api/ask" || path === "/api/logout") question.value = "";
  } catch (error) {
    $("buyer-error").textContent = error.message;
  } finally {
    buttons.forEach((button) => { button.disabled = false; });
    question.disabled = false;
    busy = false;
    if (state && !$("buyer-login").open) question.focus();
  }
}

function showBuyerLogin(hint) {
  if (hint) $("buyer-account").value = hint;
  $("buyer-login-error").textContent = "";
  if (!$("buyer-login").open) $("buyer-login").showModal();
}

$("show-buyer-login").addEventListener("click", () => showBuyerLogin());
$("close-buyer-login").addEventListener("click", () => $("buyer-login").close());
$("buyer-login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = event.submitter;
  submit.disabled = true;
  $("buyer-login-error").textContent = "";
  try {
    const reply = await api("/api/login", {role: "buyer", id: $("buyer-account").value, password: $("buyer-password").value,
      pending_query: pendingBuyerQuery, notice_token: pendingNoticeToken});
    if (reply.resumed) guestMessages = guestMessages.filter((item) => item.message !== pendingBuyerQuery);
    state = reply.state;
    pendingBuyerQuery = null;
    pendingNoticeToken = null;
    form.reset();
    $("buyer-login").close();
    render();
  } catch (error) {
    $("buyer-login-error").textContent = error.message;
  } finally {
    $("buyer-password").value = "";
    submit.disabled = false;
  }
});

$("large-text").addEventListener("click", (event) => {
  event.currentTarget.setAttribute("aria-pressed", String(document.documentElement.classList.toggle("large-text")));
});

$("ask-form").addEventListener("submit", (event) => {
  event.preventDefault();
  buyerAction("/api/ask", {message: $("question").value});
});
document.querySelectorAll("[data-question]").forEach((button) => {
  button.addEventListener("click", () => buyerAction("/api/ask", {message: button.dataset.question}));
});
$("confirm").addEventListener("click", () => buyerAction("/api/confirm", {draft_id: state.draft.id}));
$("cancel").addEventListener("click", () => buyerAction("/api/cancel", {draft_id: state.draft.id}));
$("switch-buyer").addEventListener("click", () => buyerAction("/api/logout", {}));
$("ask-shipping").addEventListener("click", () => {
  const message = state?.role === "buyer" ? "查物流" : "查快递政策";
  buyerAction("/api/ask", {message});
});
$("open-catalogue").addEventListener("click", openCatalogue);
for (const filter of ["catalogue-search", "catalogue-category"]) {
  $(filter).addEventListener("input", () => { cataloguePage = 0; renderCatalogue(); });
}
$("catalogue-previous").addEventListener("click", () => { cataloguePage -= 1; renderCatalogue(); });
$("catalogue-next").addEventListener("click", () => { cataloguePage += 1; renderCatalogue(); });
for (const tab of ["buyers", "policies", "products", "shipping", "recent", "promotions", "goal-tasks", "return-cases"]) {
  $("show-" + tab).addEventListener("click", () => staffTask(() => staffTab(tab)));
}
$("offer-period").addEventListener("change", () => staffTask(() => staffTab("promotions")));

api("/api/state").then(async (reply) => {
  if (state) return;
  state = !staffPanel && reply.state?.role === "staff" ? (await api("/api/logout", {})).state : reply.state;
  render();
  if (staffPanel && state?.role === "staff") await staffTask(staffCustomers);
}).catch((error) => {
  if (!staffPanel) $("buyer-view").hidden = false;
  else $("login-view").hidden = false;
  $(staffPanel ? "login-error" : "buyer-error").textContent = error.message;
});
