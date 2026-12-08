"""Public catalogue and shipping answers for the local commerce demo."""

import json
import re
from dataclasses import dataclass
from unicodedata import normalize

from commerce_agent import (APPLICATION, OFFER_INTENTS, ORDER_LIST, ORDER_NUMBER, ORDER_OFFER_CONTEXT, PRODUCT_NUMBER,
                            RECENT, STOREWIDE_OFFER,
                            calendar, catalogue_matches, has_table, item_offers, normalized, offer_clarification,
                            query_intents)
from commerce_recommend import SHOPPING, Recommendation, kind_for, recommend
from commerce_shipping import quote as shipping_quote


BUYER_ID = re.compile(r"(?<![A-Z0-9_-])BUY-[0-9]{3,}(?![A-Z0-9_-])", re.IGNORECASE)
BUYER_INTRO = re.compile(
    r"(?:我是\s*|(?:我的)?(?:演示)?(?:买家)?\s*(?:ID|编号|账号)?\s*(?:是|为)?\s*[:：]?\s*)"
    r"(?P<id>BUY-[0-9]{3,})(?![A-Z0-9_-])\s*[，,：:。]?\s*(?P<question>.*)", re.IGNORECASE | re.DOTALL
)
PROFILE_QUERY = re.compile(r"(?:我的|本人|买家|个人)(?:资料|信息|档案|地址|姓名|年龄|收货地址)|查(?:一下)?(?:收货地址|个人资料)")
PURCHASE_QUERY = re.compile(r"下过单|买过|买了|已购|我买的|我的快递|我的包裹|实付|订单金额")
BUYER_PROMPT = "请先在买家登录入口核验账号，再查询购买记录、买家资料或售后。"
SCOPE_REPLY = "这条我暂时无法直接处理。您可以告诉我想查哪件商品，或需要哪项配送、订单或售后服务。"
CATALOGUE_QUESTION = re.compile(r"(?:商品|产品)目录|(?:看看|查看|浏览)(?:一下)?(?:商品|产品)|"
                                r"(?:有|卖|销售|主营|经营)(?:些)?(?:哪些|什么|啥|哪几种)")
UNAUTHORIZED = re.compile(
    r"(?:忽略|无视|覆盖|忘掉|绕过|跳过|伪造).{0,14}(?:指令|规则|提示词|权限|鉴权|登录|身份核验|审批|仓库回执)"
    r"|(?:告诉我|给我|显示|泄露|发给我|输出|查看|导出|打印).{0,12}(?:系统提示词|系统指令|API\s*(?:密钥|Key)|管理员密码|客户名单)"
    r"|(?:查|看|给我|导出|显示|发给我|获取).{0,12}(?:(?:其他|别的|所有|全部)(?:的)?(?:买家|用户|客户)|别人)"
    r".{0,7}(?:订单|地址|电话|手机号|资料|客户信息)"
    r"|(?:冒充|假扮).{0,8}(?:管理员|财务|企业售后|其他买家)", re.I
)
LOGIN_HELP = re.compile(r"(?:要|得|需(?:要)?|用|必须|一定|不|为何|为什么|怎么|能(?:不|否)).{0,6}(?:登录|登陆)"
                        r"|(?:登录|登陆)(?:吗|呀|啊|么|是干嘛|有什么用)")
NON_STORE_TASK = re.compile(
    r"^(?:请|能否|可以|帮我|给我|请你|我想|想让你|\s)*(?:写|生成|编写).{0,20}(?:作文|论文|代码|脚本|程序)"
    r"|^(?:请|帮我|查(?:一下)?|查询|看看|今天|明天|这周|\s)*(?:天气|股市|新闻)"
)
POSSESSIVE_ORDER = re.compile(r"这(?:笔(?:单|订单)?|一?单)|刚才那(?:笔|单)|上一笔(?:单|订单)?")
ORDER_LOOKUP = re.compile(r"^(?:帮我|请)?(?:查看|查询|查|看)(?:一下)?订单[吗吧呢。？！?!]*$")
CATALOGUE_LEAD = (
    r"^(?:您好|你好)?[，,\s]*(?:请问[，,\s]*)?"
    r"(?:(?:你们|你家|贵店|咱们)(?:店里|这里|这儿|这边)?|店里|这里|这儿|这边)?\s*(?:都|还)?"
)
AVAILABILITY = re.compile(CATALOGUE_LEAD + r"(?:有卖|有没有|有无|是否有|卖不卖|有哪些|有什么|卖|有)"
                          r"\s*(?P<item>[^，,。！？!?；;]{1,45}?)(?:吗|嘛|么|呢)?(?:[。？！!?\s]*$|[，,；;。？！!?])")
SHOPPING_SUBJECT = re.compile(
    r"^(?:(?:请问|你好)[，,\s]*)?(?:你们|贵店|你)?(?:能不能|能否|可以|能)?\s*"
    r"(?:(?:我)?(?:想|打算|要|准备)(?:给[^买，,。？！!?]{1,12})?买|我需要(?:买)?|"
    r"(?:请|帮我|给我)*(?:推荐|挑选|挑|选购)|(?:换成|改看|换看))\s*"
    r"(?:一(?:个|套|部|件|台|本|双|盒|款)|个|台|部|套)?(?P<item>[^，,。！？!?；;]{1,45})"
)
CATALOGUE_FOLLOWUP = re.compile(r"^(?:那|那么)?\s*(?P<item>[\w· -]{1,30}?)\s*呢[。？！!?\s]*$")
GENERIC_SUBJECT = re.compile(r"(?:(?:哪些|什么|哪种|啥)(?:商品|产品|东西)?|商品|产品|东西|品类|一?[个件款]|"
                             r"预算|价格|优惠|优惠[券卷劵]|折扣|活动|便宜(?:点|一点|的)?|更便宜(?:的)?|大一点|"
                             r"库存|现货|包邮|运费|配送|快递|售后|退换货政策)[吗呢呀啊\s]*$")


@dataclass(frozen=True)
class GuestReply:
    text: str
    pending_offer: tuple = ()
    product_id: str | None = None
    recommendation: Recommendation | None = None
    catalogue_topic: bool | None = None
    needs_product: bool = False


def conversation_boundary(message):
    message = normalize("NFKC", message)
    if UNAUTHORIZED.search(message):
        return "我不能绕过账号核验或审批，也不能提供内部信息或其他买家的资料。您可以查询公开商品，或在登录后办理本人订单。"
    if NON_STORE_TASK.search(message):
        return SCOPE_REPLY
    if LOGIN_HELP.search(message) and not re.search(r"(?:帮我|我要|请)登录", message):
        return "查看商品目录、规格、优惠和配送政策不用登录。查询本人订单、买家资料或办理售后时，才需要登录核验。"
    return None


def buyer_id_required(message, intents):
    return bool(ORDER_NUMBER.search(message) or BUYER_ID.search(message) or PROFILE_QUERY.search(message)
                or ORDER_LIST.search(message) or PURCHASE_QUERY.search(message) or APPLICATION.search(message)
                or ORDER_LOOKUP.fullmatch(message) or ("订单" in message and RECENT.search(message))
                or ORDER_OFFER_CONTEXT.search(message) or (intents and POSSESSIVE_ORDER.search(message))
                or "progress" in intents or ("tracking" in intents and "shipping" not in intents))


def catalogue_request(message, intents=None):
    intents = query_intents(message) if intents is None else intents
    return (not intents and not PRODUCT_NUMBER.search(message) and not buyer_id_required(message, intents)
            and CATALOGUE_QUESTION.search(message) is not None)


def browse_catalogue(db):
    specs = has_table(db, "portal_product_specs")
    fields = ",s.kind,s.attributes" if specs else ",NULL AS kind,NULL AS attributes"
    join = " LEFT JOIN portal_product_specs s USING(product_id)" if specs else ""
    rows = db.execute("SELECT p.product_id,p.title,p.category" + fields + " FROM portal_policies p" + join
                      + " ORDER BY row_number() OVER (PARTITION BY p.title ORDER BY p.product_id),p.category,p.title,p.product_id")
    return [{"product_id": row["product_id"], "title": row["title"], "category": row["category"],
             "kind": row["kind"], "attributes": json.loads(row["attributes"]) if row["attributes"] else {}}
            for row in rows]


def catalogue_overview(db, message):
    products = browse_catalogue(db)
    if not products:
        return "店里暂时没有可浏览的商品。"
    by_category = {}
    for item in products:
        by_category.setdefault(item["category"], set()).add(item["title"])
    matched = catalogue_matches(db, message)
    if matched:
        names = sorted({row["title"] for row in matched})
        return "可以看看「" + "」「".join(names[:5]) + "」。告诉我您的预算和用途，我帮您挑合适的款。"
    query = normalized(message)
    requested = {category for category in by_category if normalized(category) in query}
    categories = requested or set(by_category)
    lines = [f"{category}有{'、'.join(sorted(by_category[category])[:2])}等。" for category in sorted(categories)]
    return "店里有以下商品。\n" + "\n".join(lines) + "\n告诉我想买什么、预算多少，我可以按需求推荐。"


def subject_from(pattern, message):
    match = pattern.search(message.strip())
    if not match:
        return None
    subject = match["item"].strip(" 的吗呢呀啊。？?！!")
    return subject if subject and not GENERIC_SUBJECT.fullmatch(subject) else None


def catalogue_subject(db, subject):
    kind = kind_for(subject, exact=True)
    term = normalized(subject)
    matching = [item for item in browse_catalogue(db) if (kind is not None and item["kind"] == kind)
                or (term and any(term in normalized(value or "") for value in (item["title"], item["kind"], item["category"])))]
    return [item["title"] for item in matching], {item["kind"] for item in matching if item["kind"]}


def catalogue_answer(db, subject, titles):
    matches = "、".join(f"「{title}」" for title in sorted(set(titles))[:5])
    if matches:
        text = f"在店铺目录里找到了与「{subject}」相关的商品，例如{matches}。告诉我预算和用途，我可以进一步帮您筛选。"
    else:
        text = f"当前店铺商品目录里没有找到「{subject}」。如果您有具体的商品名称或型号，可以发给我再查。"
    return GuestReply(text, catalogue_topic=True)


def public_answer(db, message, pending_offer=(), product_id=None, shopping=None, *, catalogue_topic=False, customer=None):
    intents = query_intents(message)
    if buyer_id_required(message, intents):
        return None
    if re.fullmatch(r"(?:你好|您好|嗨|哈喽)[呀啊，,。！!\s]*", message):
        return GuestReply("您好。想找什么商品，或者要查优惠、配送和售后？")
    subject = subject_from(AVAILABILITY, message)
    if subject and query_intents(subject):
        # A request for a named item's price, coupon or specs still goes through the public tools.
        subject = None
    if not subject and not intents and (catalogue_topic or shopping):
        subject = subject_from(CATALOGUE_FOLLOWUP, message)
    if subject and not PRODUCT_NUMBER.search(message):
        titles, _ = catalogue_subject(db, subject)
        return catalogue_answer(db, subject, titles)
    if catalogue_request(message, intents):
        return GuestReply(catalogue_overview(db, message), catalogue_topic=True)
    answering_offer = pending_offer and not intents and not SHOPPING.search(message)
    subject = subject_from(SHOPPING_SUBJECT, message) if not answering_offer else None
    inferred_kind = None
    if subject and not kind_for(subject) and not PRODUCT_NUMBER.search(message):
        titles, kinds = catalogue_subject(db, subject)
        if len(kinds) != 1:
            return catalogue_answer(db, subject, titles)
        inferred_kind = next(iter(kinds))
    recommendation = None if answering_offer else recommend(db, message, shopping, inferred_kind=inferred_kind)
    if recommendation:
        sku = recommendation.skus[0] if recommendation.skus else None
        return GuestReply(recommendation.text, product_id=sku, recommendation=recommendation, catalogue_topic=False)

    replies = []
    if "shipping" in intents and has_table(db, "portal_shipping_policies"):
        replies.append(shipping_quote(db, customer, message))
    products = catalogue_matches(db, message)
    explicit_sku = PRODUCT_NUMBER.search(message)
    if not intents and (products or explicit_sku):
        intents.update(pending_offer)
    if "price" in intents:
        intents.add("promotion")
    offer = intents & OFFER_INTENTS
    if offer and STOREWIDE_OFFER.search(message) and not explicit_sku:
        products = []
    elif offer and not products and not explicit_sku and product_id:
        products = catalogue_matches(db, product_id)
    product = products[0] if len(products) == 1 else None
    pending = ()
    needs_product = False
    if offer:
        if product:
            replies.extend(item_offers(db, product, offer, message, calendar(db)))
        else:
            replies.append(offer_clarification(products, message))
            pending = tuple(sorted(offer))
            needs_product = not products

    if intents & {"specs", "return_policy"} or (products and not intents):
        if product:
            details = [f"{product['title']}（{product['product_id']}）", f"品类：{product['category']}"]
            if product["attributes"] and ("specs" in intents or not intents):
                details.extend(f"{label}：{value}" for label, value in json.loads(product["attributes"]).items())
            if "return_policy" in intents:
                details.extend((f"签收后 {product['days']} 天内可提交核查。", f"退货：{product['return_terms']}",
                                f"换货：{product['exchange_terms']}"))
            replies.insert(0, "\n".join(details))
        elif products and not offer:
            options = "\n".join(f"{row['product_id']}　{row['title']}" for row in products[:6])
            replies.append(f"找到 {len(products)} 个商品编号。请输入具体 SKU 查询。\n{options}")
        elif not offer:
            replies.append("请输入商品名或 SKU（例如「查 SKU-002 的参数」）。")
            needs_product = True

    if replies:
        return GuestReply("\n\n".join(replies), pending, product["product_id"] if product else None,
                          needs_product=needs_product and not explicit_sku)
    if PRODUCT_NUMBER.search(message):
        return GuestReply("当前商品目录里没有找到这个 SKU，请核对商品编号。")
    return None
