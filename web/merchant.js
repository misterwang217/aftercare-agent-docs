"use strict";

const get = (id) => document.getElementById(id);
const refresh = get("merchant-refresh");
const report = get("merchant-report");
const error = get("merchant-error");
const yuan = new Intl.NumberFormat("zh-CN", { style: "currency", currency: "CNY" });

async function loadBrief() {
  refresh.disabled = true;
  error.hidden = true;
  try {
    const response = await fetch("/api/merchant");
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    get("merchant-shop").textContent = data.shop;
    get("merchant-paid").textContent = yuan.format(data.paid_cents / 100);
    get("merchant-refunded").textContent = yuan.format(data.refunded_cents / 100);
    get("merchant-orders").textContent = data.order_count;
    get("merchant-refunds").textContent = data.refund_count;
    report.hidden = false;
  } catch (failure) {
    report.hidden = true;
    error.textContent = failure instanceof TypeError ? "无法连接店铺简报，请刷新重试。" : failure.message;
    error.hidden = false;
  } finally {
    refresh.disabled = false;
  }
}

refresh.addEventListener("click", loadBrief);
loadBrief();
