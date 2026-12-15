"""Order-scoped conversation for the local buyer portal."""

import json
import re
from dataclasses import dataclass
from unicodedata import normalize

from aftercare import PRODUCT_ISSUE
from commerce_coupons import coupon_offer
from commerce_model import classify
from commerce_shipping import SHIP_POLICY_INTENT, quote as shipping_quote
from partial_returns import demo_quantity, money


ORDER_NUMBER = re.compile(r"ORD-\d{4,}(?!\d)", re.IGNORECASE)
PRODUCT_NUMBER = re.compile(r"SKU-\d{3,}(?!\d)", re.IGNORECASE)
SELECT_ORDER = re.compile(r"(?:我选(?:择)?|选(?:择)?)?\s*(ORD-\d{4,})[。！!\s]*", re.IGNORECASE)
APPLICATION = re.compile(r"(?:申请(?:退货|换货|售后)|(?:我想|我要|请帮我)(?:退货|换货))")
CAUSE = re.compile(r"(?:原因\s*(?:是|为)?|因为)\s*[：:]?\s*(.+)")
RECENT = re.compile(r"(?:最近|近)(?:七|7)天")
ORDER_LIST = re.compile(r"订单列表|订单记录|(?:我的|本人)(?:历史|全部|所有)?订单|购买记录|购买信息|购物记录|下单记录|买过什么|下过哪些单")
QUERY_TERMS = {
    "specs": r"参数|规格|芯片|屏幕|香型|气味|容积|尺寸|容量",
    "price": r"价格|多少钱|问价|单价|实付|付款|到手价",
    "promotion": r"优惠价|促销|折扣价|活动价|打折",
    "coupon": r"优惠[券卷劵]|领[券劵]|有[券劵]|给(?:张|个|点)[券劵]|可用券|店铺券|优惠码",
    "tracking": r"运单|物流|跟踪|查(?:一下)?快递|发货|到哪",
    "return_policy": r"退货|换货|退换|售后政策|能退|怎么退|可以退",
    "progress": r"(?:售后|工单|退款).*进度|进度.*(?:售后|工单|退款)",
}
OFFER_INTENTS = {"coupon", "promotion"}
ORDER_OFFER_CONTEXT = re.compile(r"我买的|我买过|我购买的|已购|这笔单|这笔订单|我的订单|本人订单")
STOREWIDE_OFFER = re.compile(r"全店|全站|所有|全部|每款|哪些商品|优惠清单")
ORDER_DATA = """
    SELECT o.id,o.title,o.status,o.shipping,o.carrier,o.paid,d.ordered_at,d.unit_cents,d.waybill,
           p.product_id,p.category,p.return_terms,p.exchange_terms,p.days,p.coupon_code,
           p.coupon_min_cents,p.coupon_cents,l.quantity
    FROM orders o JOIN portal_orders d ON d.order_id=o.id
    JOIN portal_policies p ON p.product_id=d.product_id
    JOIN order_lines l ON l.order_id=o.id AND l.line_id=p.product_id
"""


def has_table(db, name):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (name,)).fetchone() is not None


def calendar(db):
    if has_table(db, "portal_calendar"):
        row = db.execute("SELECT from_date,as_of FROM portal_calendar WHERE id=1").fetchone()
        return dict(row) if row else None
    return None


def tracking(db, order_id=None):
    sql = "SELECT order_id,happened_at,label,location FROM portal_tracking_nodes"
    return [dict(row) for row in db.execute(
        sql + (" WHERE order_id=?" if order_id else "") + " ORDER BY order_id,ordinal",
        (order_id,) if order_id else (),
    )]


def normalized(text):
    return re.sub(r"[\W_]+", "", normalize("NFKC", text).casefold())


def title_terms(title):
    # Brand-prefixed display names such as "Apple iPhone 15 Pro" are also searchable without the brand.
    first, space, rest = title.partition(" ")
    return {normalized(title), normalized(rest)} if space else {normalized(first)}


def catalogue_matches(db, message):
    specs = has_table(db, "portal_product_specs")
    detail = ",s.kind,s.attributes" if specs else ",NULL AS kind,NULL AS attributes"
    join = " LEFT JOIN portal_product_specs s USING(product_id)" if specs else ""
    sql = "SELECT p.*" + detail + " FROM portal_policies p" + join
    skus = sorted({item.upper() for item in PRODUCT_NUMBER.findall(message)})
    if skus:
        placeholders = ",".join("?" for _ in skus)
        return db.execute(f"{sql} WHERE p.product_id IN ({placeholders}) ORDER BY p.product_id", skus).fetchall()
    products = db.execute(sql + " ORDER BY p.product_id").fetchall()
    query = normalized(message)
    names = {row["title"] for row in products
             if any(len(term) >= 2 and term in query for term in title_terms(row["title"]))}
    if names:
        return [row for row in products if row["title"] in names]
    return [row for row in products if row["kind"] and normalized(row["kind"]) in query]


def query_intents(message):
    price_text = re.sub(r"优惠价(?:格)?|折扣价(?:格)?", "", message)
    tracking_text = re.sub(r"(?:快递|物流)政策", "", message)
    texts = {"price": price_text, "tracking": tracking_text}
    intents = {key for key, pattern in QUERY_TERMS.items() if re.search(pattern, texts.get(key, message))}
    if SHIP_POLICY_INTENT.search(message):
        intents.add("shipping")
    if "promotion" not in intents and re.search(r"优惠|折扣|便宜(?:一点|点|些)", message):
        intents.add("coupon")
    return intents


def order_lines(rows):
    return "\n".join(f"{row['id']}　{row['title']}　{row['ordered_at'][:10]}　{row['status']}" for row in rows)


def promotion_answer(db, order, snapshot, historical):
    if not snapshot:
        return "当前演示库未导入分时优惠价。"
    sql = "SELECT from_date,through_date,reference_cents,price_cents FROM portal_promotions WHERE product_id=?"
    args = (order["product_id"],)
    if not historical:
        sql += " AND from_date<=? AND through_date>=?"
        args += (snapshot["as_of"], snapshot["as_of"])
    offers = db.execute(sql + " ORDER BY from_date DESC", args).fetchall()
    if not offers:
        return f"{order['title']}目前没有活动价。"
    lines = [
        f"{row['from_date']} 至 {row['through_date']}　参考价 ¥{money(row['reference_cents'])}，优惠价 ¥{money(row['price_cents'])}"
        for row in offers
    ]
    return order["title"] + " 的模拟分时优惠价\n" + "\n".join(lines)


def item_offers(db, product, intents, message, snapshot):
    replies = []
    if "coupon" in intents:
        replies.append(coupon_offer(db, product, snapshot["as_of"] if snapshot else None))
    if "promotion" in intents:
        replies.append(promotion_answer(db, product, snapshot, "历史" in message or "各时段" in message))
    return replies


def offer_clarification(products, message):
    if products:
        reply = "不同规格参加的活动可能不同。您看的是哪个规格？发我商品型号或 SKU，我帮您查。"
        if len({row["title"] for row in products}) == 1:
            reply += "这款商品的部分编号有 " + "、".join(row["product_id"] for row in products[:4]) + "。"
        return reply
    if PRODUCT_NUMBER.search(message):
        return "我没查到这个商品编号，您可以核对一下 SKU 或发商品名。"
    return "您想买哪款商品？发我商品名或 SKU，我帮您看看有没有优惠。"


def tracking_answer(db, order, shipment, snapshot):
    order_id = order["id"]
    nodes = tracking(db, order_id) if snapshot else []
    heading = f"{order['carrier']}　{order['waybill']}（模拟运单）" if order["carrier"] and order["waybill"] else (
        f"承运商 {order['carrier']}，暂无运单号。" if order["carrier"] else "暂无承运商或运单号。"
    )
    if nodes:
        return heading + "\n" + "\n".join(
            f"{row['happened_at'][5:16].replace('T', ' ')}  {row['label']}  {row['location']}" for row in nodes
        )
    history = "\n".join(f"{event['at'][5:16].replace('T', ' ')}  {event['status']}" for event in shipment.get("events", []))
    status = shipment["status"] if shipment.get("events") or not order["carrier"] else order["shipping"] or order["status"]
    return heading + f"\n{status}" + (f"\n{history}" if history else "")


@dataclass(frozen=True)
class Choice:
    message: str
    candidates: list
    intents: set


@dataclass(frozen=True)
class Application:
    order_id: str
    kind: str
    quantity: int


class BuyerAgent:
    def __init__(self, business, customer, complete=None):
        self.business = business
        self.customer = customer
        self.complete = complete
        self.choice = None
        self.application = None
        self.offer_intents = set()
        self.offer_product = None
        self.receipts = []

    def choices(self):
        return self.choice.candidates if self.choice else []

    def call(self, name, args):
        result = self.business.call(name, args)
        receipt = {"tool": name}
        if "order_id" in args:
            receipt["order_id"] = args["order_id"]
        self.receipts.append(receipt)
        return result

    def own_order(self, order_id):
        order = self.business.db.execute(ORDER_DATA + " WHERE o.id=? AND o.customer=?",
                                         (order_id, self.customer)).fetchone()
        if order:
            self.call("lookup", {"order_id": order_id})
        return order

    def own_orders(self):
        # Use the existing order tool for the owner boundary, then attach dates and catalogue metadata.
        summaries = {row["id"]: row for row in self.call("list_orders", {})}
        db = self.business.db
        specs = has_table(db, "portal_product_specs")
        kind = "s.kind" if specs else "NULL"
        join = " LEFT JOIN portal_product_specs s ON s.product_id=p.product_id" if specs else ""
        details = db.execute(f"""
            SELECT o.id,d.ordered_at,d.product_id,p.category,{kind} AS kind
            FROM orders o JOIN portal_orders d ON d.order_id=o.id
            JOIN portal_policies p ON p.product_id=d.product_id{join}
            WHERE o.customer=? ORDER BY d.ordered_at DESC,o.id
        """, (self.customer,))
        return [dict(summaries[row["id"]], **{key: row[key] for key in row.keys() if key != "id"}) for row in details]

    def named_orders(self, message):
        sku = {item.upper() for item in PRODUCT_NUMBER.findall(message)}
        db = self.business.db
        if sku:
            return [row for row in self.own_orders() if row["product_id"] in sku]
        query = normalized(message)
        names = set()
        for item in db.execute("SELECT DISTINCT title FROM portal_policies"):
            if any(len(term) >= 2 and term in query for term in title_terms(item["title"])):
                names.add(item["title"])
        if names:
            return [row for row in self.own_orders() if row["title"] in names]
        kinds = set()
        if has_table(db, "portal_product_specs"):
            kinds = {row["kind"] for row in db.execute("SELECT DISTINCT kind FROM portal_product_specs")
                     if normalized(row["kind"]) in query}
            kinds.update(kind for alias, kind in (("香薰", "香薰机"), ("耳机", "无线耳机"), ("iphone", "手机"))
                         if alias in query)
        if kinds:
            return [row for row in self.own_orders() if row["kind"] in kinds]
        return None

    def order_list(self, snapshot):
        if not snapshot:
            orders = self.own_orders()
            return "这是您账号下的订单。回复订单号即可继续查询。\n" + order_lines(orders) if orders else "当前账号暂无订单。"
        recent = {row["order_id"]: row["arrival"] for row in self.business.db.execute(
            "SELECT r.order_id,r.arrival FROM portal_recent_orders r JOIN orders o ON o.id=r.order_id WHERE o.customer=?",
            (self.customer,))}
        orders = [dict(row, status=recent[row["id"]]) for row in self.own_orders() if row["id"] in recent]
        if not orders:
            return "本次七天演示中，您的账号没有新增订单。"
        return f"您在 {snapshot['from_date']} 至 {snapshot['as_of']} 的订单\n" + order_lines(orders)

    def start_application(self, order, message):
        kind = "换货" if "换货" in message else "退货"
        quantity = demo_quantity(message)
        request = Application(order["id"], kind, 1 if quantity is None else quantity)
        reason = CAUSE.search(message)
        if reason:
            return self.draft_application(order, request, reason[1].strip())
        self.application = request
        return order["id"], "请补充退换原因，例如「原因是收到的商品破损」。"

    def draft_application(self, order, request, reason):
        self.call("draft_partial_return", {
            "order_id": order["id"], "line_id": order["product_id"], "quantity": request.quantity,
            "reason": f"{request.kind}申请：{reason}",
        })
        return order["id"], f"已为 {order['id']} 起草{request.kind}申请。请核对数量和理由，再点击确认提交。此申请由人工核查。"

    def fulfilled_answers(self, order, intents, message, snapshot, shipping):
        db, order_id = self.business.db, order["id"]
        replies = []
        if "specs" in intents and has_table(db, "portal_product_specs"):
            row = db.execute("SELECT kind,attributes FROM portal_product_specs WHERE product_id=?",
                             (order["product_id"],)).fetchone()
            if row:
                attributes = "\n".join(f"{key}：{value}" for key, value in json.loads(row["attributes"]).items())
                replies.append(f"{order['title']}（{order['product_id']}）\n{row['kind']} · 模拟规格\n{attributes}")
        if "price" in intents:
            paid = f"{order['paid']} 元" if order["paid"] is not None else "暂无"
            replies.append(f"{order['title']}\n演示单价 {money(order['unit_cents'])} 元 × {order['quantity']} 件\n演示订单金额 {paid}。")
        if "shipping" in intents and shipping:
            replies.append(shipping_quote(db, self.customer, message, order_id, snapshot["as_of"] if snapshot else None))
        if "tracking" in intents or ("shipping" in intents and not shipping):
            shipment = self.call("shipment_timeline", {"order_id": order_id})
            replies.append(tracking_answer(db, order, shipment, snapshot))
        replies.extend(item_offers(db, order, intents, message, snapshot))
        if "return_policy" in intents:
            replies.append(f"{order['title']} 的模拟规则\n签收后 {order['days']} 天内可提交核查。\n"
                           f"退货：{order['return_terms']}\n换货：{order['exchange_terms']}")
        if "progress" in intents:
            result = self.call("progress", {"order_id": order_id})
            item = f"工单 #{result['id']}，" if "id" in result else ""
            replies.append(f"{order_id}　{item}{result['status']}。")
        return "\n\n".join(replies) if replies else (
            f"{order_id}　{order['title']}\n{order['ordered_at'][:10]}　{order['status']}　{order['quantity']} 件"
            "\n可继续问商品参数、价格、优惠券、退换条件、物流或售后进度。"
        )

    def answer(self, message):
        db = self.business.db
        self.receipts = []
        previous_choice = self.choice
        previous_application = self.application
        previous_offer = self.offer_intents
        self.offer_intents = set()
        self.choice = self.application = None
        selector = SELECT_ORDER.fullmatch(message)
        explicit = set(number.upper() for number in ORDER_NUMBER.findall(message))
        if len(explicit) > 1:
            return None, "请每次提供一个订单号，便于核对。"
        resumed = selector and previous_choice and any(row["id"] == selector[1].upper() for row in previous_choice.candidates)
        if resumed:
            message = previous_choice.message
        intents = previous_choice.intents if resumed else query_intents(message)
        snapshot = calendar(db)
        shipping = has_table(db, "portal_shipping_policies")
        application = APPLICATION.search(message) and not re.search(r"[?？]|能否|可以|怎么|条件|要求|政策", message)
        if previous_application and not explicit and not application and not re.search(r"[?？]|^(?:查|请问|帮我查)", message):
            if re.fullmatch(r"(?:先)?(?:取消|不申请|算了)[。！!]?", message):
                return previous_application.order_id, "已结束这次申请。"
            reason = CAUSE.fullmatch(message)
            if reason or PRODUCT_ISSUE.search(message) or message.startswith(("不想要", "买错", "发错")):
                order = self.own_order(previous_application.order_id)
                if order:
                    quantity = demo_quantity(message)
                    request = Application(order["id"], previous_application.kind,
                                          previous_application.quantity if quantity is None else quantity)
                    return self.draft_application(order, request, reason[1].strip() if reason else message)
        if not explicit and snapshot and RECENT.search(message) and ("订单" in message or ORDER_LIST.search(message)):
            return None, self.order_list(snapshot)
        if not explicit and ORDER_LIST.search(message) and not intents and not application:
            return None, self.order_list(None)

        continuing_offer = False
        if previous_offer and not intents and not explicit and not application:
            products = catalogue_matches(db, message)
            if products or PRODUCT_NUMBER.search(message):
                intents = previous_offer.copy()
                continuing_offer = True

        if self.complete and not selector and not application and not continuing_offer:
            try:
                recognized = classify(self.complete, message)
            except OSError as error:
                self.application = previous_application
                self.choice = previous_choice
                self.offer_intents = previous_offer
                raise ValueError("DeepSeek 暂未响应，请重试这条消息。") from error
            self.receipts.append({"tool": "classify_buyer_query", "intents": sorted(recognized)})
            intents |= recognized

        order_id = next(iter(explicit), None)
        if not order_id and not application and intents & OFFER_INTENTS and STOREWIDE_OFFER.search(message):
            self.offer_product = None
            self.offer_intents = intents & OFFER_INTENTS
            return None, offer_clarification([], message)
        if (not order_id and not application and not ORDER_OFFER_CONTEXT.search(message)
                and intents & OFFER_INTENTS and intents <= OFFER_INTENTS | {"shipping"}):
            products = catalogue_matches(db, message)
            if not products and not PRODUCT_NUMBER.search(message) and self.offer_product:
                products = catalogue_matches(db, self.offer_product)
            if products or PRODUCT_NUMBER.search(message) or not self.business.selected_order:
                replies = []
                if len(products) == 1:
                    self.offer_product = products[0]["product_id"]
                    replies.extend(item_offers(db, products[0], intents, message, snapshot))
                else:
                    self.offer_product = None
                    self.offer_intents = intents & OFFER_INTENTS
                    replies.append(offer_clarification(products, message))
                if "shipping" in intents and shipping:
                    replies.append(shipping_quote(db, self.customer, message))
                return None, "\n\n".join(replies)
        if not order_id:
            matched = self.named_orders(message)
            if matched is not None:
                if not matched:
                    return None, "您的订单中未找到匹配的商品。可以输入完整商品编号或查看我的订单。"
                if len(matched) > 1 and not any(term in message for term in ("最近一笔", "最近买的", "最新一笔")):
                    self.choice = Choice(message, matched, intents)
                    return None, "找到多笔本人订单，请选择一笔继续。\n" + order_lines(matched)
                order_id = matched[0]["id"]
            else:
                order_id = self.business.selected_order

        if not order_id and intents == {"shipping"} and shipping and not application:
            return None, shipping_quote(db, self.customer, message)
        if not order_id:
            if application or intents - {"shipping", "coupon"}:
                candidates = self.own_orders()
                if len(candidates) > 1:
                    self.choice = Choice(message, candidates, intents)
                    return None, "请选择一笔本人订单继续。\n" + order_lines(candidates)
                if candidates:
                    order_id = candidates[0]["id"]
        if not order_id:
            return None, "请输入本人订单号、商品名或 SKU，也可以先发送「查看我的订单」。"
        order = self.own_order(order_id)
        if not order:
            return None, "当前账号没有可查询的这笔订单。"
        self.offer_product = None
        if application:
            return self.start_application(order, message)
        return order_id, self.fulfilled_answers(order, intents, message, snapshot, shipping)
