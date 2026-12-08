"""Recommend demo catalogue configurations from a buyer's shopping criteria."""

import json
import re
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from unicodedata import normalize

from commerce_agent import PRODUCT_NUMBER, calendar, catalogue_matches, has_table, query_intents
from partial_returns import money


KINDS = (
    ("无线耳机", r"耳机|耳塞"), ("平板电脑", r"平板|iPad"), ("笔记本", r"笔记本|MacBook|电脑"),
    ("手机", r"手机|iPhone"), ("香薰机", r"香薰|扩香"), ("空气净化器", r"净化器"),
    ("智能马桶盖", r"马桶盖"), ("床品套装", r"四件套|床品"), ("收纳盒", r"收纳盒"),
    ("浴巾", r"浴巾"), ("清洁巾", r"清洁巾"), ("服装", r"衣服|T恤|卫衣|裤子"),
    ("鞋类", r"鞋"), ("美妆与护肤", r"美妆|护肤|口红"), ("零食", r"零食|坚果"),
    ("饮品与乳品", r"酸奶|饮料|矿泉水"), ("羽毛球拍", r"球拍"),
)
METRICS = {
    "storage": ("存储容量", ("存储容量", "固态存储", "存储"), "GB"),
    "battery": ("电池容量", ("电池容量",), "mAh"),
    "playback": ("连续播放", ("连续播放",), "小时"),
    "tank": ("水箱容积", ("水箱容积",), "mL"),
}
PRIMARY_METRIC = {"手机": "storage", "笔记本": "storage", "平板电脑": "storage", "无线耳机": "playback", "香薰机": "tank"}
LARGE_TARGET = {"storage": 256, "battery": 5000, "playback": 7, "tank": 300}
BRANDS = {"苹果": "Apple", "Apple": "Apple", "iPhone": "Apple", "iPad": "Apple", "MacBook": "Apple",
          "华为": "华为", "小米": "小米", "联想": "联想",
          "索尼": "Sony", "Sony": "Sony", "无印良品": "MUJI", "MUJI": "MUJI"}
SHOPPING = re.compile(r"推荐|挑(?:一|几)?款|帮我选|怎么选|哪款.{0,5}(?:合适|划算|值得|好用)|(?:我|准备|打算|想|需要|要)(?:想|要|需要)?买|我需要|我想要")
LOW_PRICE = re.compile(r"便宜|省钱|性价比|价格(?:要|比较|偏)?低|低价|低预算|预算(?:有限|不多)")
LARGER = re.compile(r"大容量|容量大|容量.{0,4}(?:大|多|够)|存储.{0,4}(?:大|多|够)|续航.{0,4}(?:久|长|强)|"
                    r"(?:大|长)(?:存储|电池|续航)|空间(?:大|够)|(?:装|存).{0,4}(?:照片|视频)|再大|更大|再长|更长")
CHEAPER = re.compile(r"(?:再|更|还(?:要|能))便宜|比(?:这款|刚才|上一款).{0,4}(?:便宜|省)|价格再低|降(?:点|一点|一些)价")
MORE = re.compile(r"再大|更大|再长|更长|多一点|再多|更久")
CAPACITY_SHORTFALL = re.compile(
    r"(?:容量|存储|硬盘|空间|电池|续航|能装的).{0,10}(?:太小|很小|偏小|有点小|小了|太少|不够|不大|太短)"
    r"|^(?:这款)?(?:还是|有点|实在)?(?:太小|太少|不够用|装不下)[了呀啊。！？!?]*$"
)
REJECTED_MEASURE = re.compile(r"\s*(?:还是|也|实在|确实)?\s*(?:太小|很小|偏小|太少|不够|不大|太短|装不下)")
REPEATED_REPLY = re.compile(
    r"(?:回复|回答|推荐).{0,6}(?:一样|相同|重复)"
    r"|(?:一样|相同|重复).{0,5}(?:内容|回复|回答|推荐)"
    r"|(?:只会|老是|总是|一直)(?:在|给我)?重复|^(?:怎么|为什么)(?:又|还是)(?:一样|重复)[了呢?？]*$"
)
CAPACITY_FIRST = re.compile(r"(?:容量|存储|电池|续航|空间)(?:更重要|优先|第一)|优先(?:大容量|存储|电池|续航|容量)|越大越好")
PRICE_FIRST = re.compile(r"价格优先|越便宜越好|优先(?:便宜|价格|省钱)|最便宜")
SWITCH = re.compile(r"换成|换个|换看|只看|改成|改看")
UNVERIFIED_PREFERENCES = {"拍照表现": r"拍照.{0,4}(?:好|强|清楚)|夜景|相机|像素", "防水等级": r"防水", "降噪效果": r"降噪"}
AMOUNT = r"(?:\d{1,7}(?:\.\d{1,2})?\s*[kK千万]?|[一二两三四五六七八九十百千万零〇]+)"
BUDGET = re.compile(rf"(?:预算(?:是|为)?|最多|最高|不超过|上限|控制在|压到)\s*[:：¥￥]?\s*({AMOUNT})|"
                    rf"({AMOUNT})\s*(?:元|块钱|块)?\s*(?:以内|以下|左右|封顶|之内)")
MEASURES = {
    "storage": re.compile(r"(\d+(?:\.\d+)?)\s*(TB|GB|[TG])(?![a-z])", re.I),
    "battery": re.compile(r"(\d{3,5})\s*(?:mAh|毫安时)", re.I),
    "playback": re.compile(r"(\d+(?:\.\d+)?)\s*(?:小时|h\b)", re.I),
    "tank": re.compile(r"(\d+(?:\.\d+)?)\s*(mL|毫升|L|升)(?![a-z])", re.I),
}


@dataclass(frozen=True)
class ShoppingRequest:
    kind: str | None = None
    model: str | None = None
    budget: int | None = None
    brand: str | None = None
    focus: str | None = None
    minimums: dict = field(default_factory=dict)
    above: dict = field(default_factory=dict)
    larger: bool = False
    priority: str = "value"
    last_price: int | None = None
    last_measure: int | None = None
    last_skus: tuple = ()


@dataclass(frozen=True)
class Recommendation:
    text: str
    request: ShoppingRequest
    skus: tuple = ()


def kind_for(text, *, exact=False):
    match = re.fullmatch if exact else re.search
    return next((kind for kind, pattern in KINDS if match(pattern, text, re.I)), None)


def seed_phone_specs(db):
    """Fill missing synthetic fields in both current and older demo databases."""
    if not has_table(db, "portal_product_specs"):
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        promotions = has_table(db, "portal_promotions")
        join = " LEFT JOIN (SELECT product_id,MAX(reference_cents) AS price FROM portal_promotions GROUP BY product_id) q USING(product_id)" if promotions else ""
        order = "p.title,q.price,s.product_id" if promotions else "p.title,s.product_id"
        rows = db.execute("SELECT s.product_id,s.attributes,p.title FROM portal_product_specs s JOIN portal_policies p USING(product_id)"
                          + join + " WHERE s.kind='手机' ORDER BY " + order).fetchall()
        variants = {}
        for sku, attributes, title in rows:
            variants.setdefault(title, []).append((sku, attributes))
        for group in variants.values():
            for index, (sku, attributes) in enumerate(group):
                tier = 0 if index == 0 else 1 + index * 3 // len(group)
                add_phone_specs(db, sku, attributes, tier)


def add_phone_specs(db, sku, attributes, tier):
    if not PRODUCT_NUMBER.fullmatch(sku):
        return
    data = json.loads(attributes)
    if "存储容量" in data and "电池容量" in data:
        return
    serial = int(sku.split("-")[1])
    storage = (128, 256, 512, 1024)[tier]
    battery = (4400, 4600, 5000, 5200, 5500)[serial % 5]
    data.setdefault("存储容量", f"{storage} GB")
    data.setdefault("电池容量", f"{battery} mAh")
    db.execute("UPDATE portal_product_specs SET attributes=? WHERE product_id=?", (json.dumps(data, ensure_ascii=False), sku))


def shopping_context(value):
    def bounded(item):
        return item if type(item) is int and 0 < item <= 100_000_000 else None

    def metric_values(item):
        if not isinstance(item, dict):
            return {}
        return {metric: bounded(item.get(metric)) for metric in METRICS if bounded(item.get(metric))}

    if not isinstance(value, dict):
        return None
    model = value.get("model")
    kind = value.get("kind")
    skus = value.get("last_skus")
    return ShoppingRequest(
        kind=kind if isinstance(kind, str) and 0 < len(kind) <= 40 else None,
        model=model if isinstance(model, str) and 0 < len(model) <= 120 else None,
        budget=bounded(value.get("budget")),
        brand=next((brand for brand in BRANDS.values() if brand == value.get("brand")), None),
        focus=next((metric for metric in METRICS if metric == value.get("focus")), None),
        minimums=metric_values(value.get("minimums")),
        above=metric_values(value.get("above")),
        larger=value.get("larger") is True,
        priority="capacity" if value.get("priority") == "capacity" else "value",
        last_price=bounded(value.get("last_price")), last_measure=bounded(value.get("last_measure")),
        last_skus=tuple(sku for sku in skus[:2] if isinstance(sku, str) and PRODUCT_NUMBER.fullmatch(sku))
        if isinstance(skus, list) else (),
    )


def amount_cents(text):
    value = text.strip().lower().replace(" ", "")
    digits = dict(zip("零一二三四五六七八九", range(10))) | {"两": 2, "〇": 0}
    units = {"十": 10, "百": 100, "千": 1000, "万": 10000}
    if value[0] in digits or value[0] in units:
        total = digit = 0
        for symbol in value:
            if symbol in units:
                total += (digit or 1) * units[symbol]
                digit = 0
            else:
                digit = digits[symbol]
        result = (total + digit) * 100
    else:
        multiplier = {"千": 1000, "万": 10000, "k": 1000}.get(value[-1], 1)
        try:
            result = int(Decimal(value[:-1] if multiplier > 1 else value) * multiplier * 100)
        except InvalidOperation:
            return None
    return result if 0 < result <= 100_000_000 else None


def measure(text, field):
    matched = MEASURES[field].search(str(text))
    if not matched:
        return None
    unit = matched[2].lower() if matched.lastindex == 2 else ""
    scale = 1024 if unit in {"tb", "t"} else 1000 if unit in {"l", "升"} else 1
    return int(Decimal(matched[1]) * scale)


def interpret(message, previous, inferred_kind=None):
    text = normalize("NFKC", message).strip()
    # Named SKU queries continue through the existing product/offer path.
    explicit_offer = re.search(r"优惠[券卷劵]|店铺券|有[券劵]|领[券劵]|优惠码|给(?:张|个|点)[券劵]", text)
    if PRODUCT_NUMBER.search(text) or explicit_offer or query_intents(text) & {"promotion", "progress", "return_policy", "tracking"}:
        return None
    kind = inferred_kind or kind_for(text)
    budget_match = BUDGET.search(text)
    bare_budget = re.fullmatch(rf"({AMOUNT})\s*(?:元|块钱|块)?[。!?]?", text) if previous else None
    budget_text = (budget_match[1] or budget_match[2]) if budget_match else bare_budget[1] if bare_budget else None
    budget = amount_cents(budget_text) if budget_text else None
    explicit_constraints, rejected = {}, {}
    for metric, pattern in MEASURES.items():
        for match in pattern.finditer(text):
            number = measure(match[0], metric)
            if number:
                requirements = rejected if REJECTED_MEASURE.match(text, match.end()) else explicit_constraints
                requirements[metric] = number
    larger, cheaper = bool(LARGER.search(text)), bool(CHEAPER.search(text))
    shortfall = bool(rejected or (previous and CAPACITY_SHORTFALL.search(text)))
    primary = PRIMARY_METRIC.get(kind or (previous.kind if previous else None))
    focus = (next(iter(explicit_constraints), None)
             or next(iter(rejected), None)
             or ("battery" if "电池" in text or ("续航" in text and primary == "storage") else None)
             or ("storage" if re.search(r"存储|硬盘|照片|装.{0,4}视频", text) else None)
             or primary)
    brand = next((name for label, name in BRANDS.items() if re.search(re.escape(label), text, re.I)), None)
    criteria = (budget is not None or explicit_constraints or rejected or larger or LOW_PRICE.search(text) or PRICE_FIRST.search(text)
                or CAPACITY_FIRST.search(text) or any(re.search(pattern, text) for pattern in UNVERIFIED_PREFERENCES.values()))
    continuing = previous and (criteria or cheaper or shortfall or (kind and not previous.kind)
                               or ((kind or brand) and SWITCH.search(text)))
    if not (SHOPPING.search(text) or inferred_kind or (kind and criteria) or continuing):
        return None
    if previous is None or (kind is not None and kind != previous.kind and previous.kind is not None):
        previous = ShoppingRequest()
    focus = focus if explicit_constraints or rejected or re.search(r"存储|硬盘|电池|续航|照片|水箱|容积", text) else previous.focus or focus
    minimums = previous.minimums | explicit_constraints
    above = previous.above.copy()
    for metric, value in rejected.items():
        above[metric] = max(above.get(metric, 0), value)
    for metric in explicit_constraints:
        above.pop(metric, None)
    last_measure = previous.last_measure if focus == previous.focus else None
    if cheaper and previous.last_price and budget is None:
        budget = previous.last_price - 1
    if (shortfall or MORE.search(text)) and last_measure and focus not in (explicit_constraints | rejected):
        above[focus] = max(above.get(focus, 0), last_measure)
    priority = "capacity" if CAPACITY_FIRST.search(text) else "value" if PRICE_FIRST.search(text) or cheaper else previous.priority
    model = None if SWITCH.search(text) else previous.model
    return replace(previous, kind=kind or previous.kind, budget=budget if budget is not None else previous.budget,
                   brand=brand or previous.brand, model=model, focus=focus, minimums=minimums, above=above,
                   larger=previous.larger or larger or shortfall, priority=priority, last_measure=last_measure)


def candidates(db, request, snapshot):
    rows = db.execute("""SELECT p.product_id,p.title,s.attributes,MAX(q.reference_cents) AS reference,
                          MIN(CASE WHEN ? BETWEEN q.from_date AND q.through_date THEN q.price_cents END) AS activity
                         FROM portal_policies p JOIN portal_product_specs s USING(product_id)
                         JOIN portal_promotions q USING(product_id) WHERE s.kind=?
                         GROUP BY p.product_id ORDER BY p.product_id""", (snapshot["as_of"], request.kind))
    for row in rows:
        if request.model and row["title"] != request.model:
            continue
        if request.brand and not row["title"].casefold().startswith(request.brand.casefold()):
            continue
        attributes = json.loads(row["attributes"])
        values = {}
        for metric, (_, labels, _) in METRICS.items():
            values[metric] = next((size for label in labels if (size := measure(attributes.get(label, ""), metric))), 0)
        price = row["activity"] or row["reference"]
        if request.budget is not None and price > request.budget:
            continue
        if (all(values[metric] >= minimum for metric, minimum in request.minimums.items())
                and all(values[metric] > value for metric, value in request.above.items())):
            yield {"sku": row["product_id"], "title": row["title"], "price": price, "activity": row["activity"], "values": values}


def ask_next_preference(request):
    label, _, unit = METRICS.get(request.focus, ("规格", (), ""))
    anchor = request.above.get(request.focus)
    context = []
    if anchor:
        context.append(f"您希望{label}超过 {anchor} {unit}。")
    if request.last_skus and request.last_measure:
        context.append(f"目前首选是 {request.last_measure} {unit}。")
    if request.budget is None:
        context.append(f"您能接受的最高价格是多少？我会在这个范围内找{label}合适的{request.kind}。")
    else:
        context.append(f"在 ¥{money(request.budget)} 的预算内，您希望{label}至少达到多少？")
    return Recommendation("".join(context), request, request.last_skus)


def recommend(db, message, previous=None, *, inferred_kind=None):
    if previous and previous.kind and REPEATED_REPLY.search(message):
        return ask_next_preference(previous)
    request = interpret(message, previous, inferred_kind)
    if request is None:
        return None
    if not request.kind:
        return Recommendation("您想买哪类商品，预算大概多少？也可以直接说「想买一部手机，存储大一点，价格低一些」。", request)
    unverified = [label for label, pattern in UNVERIFIED_PREFERENCES.items() if re.search(pattern, message)]
    if unverified:
        return Recommendation(f"当前商品资料缺少{'、'.join(unverified)}，我无法据此判断哪款更好。您是否想先按预算和现有规格挑选？", request)
    snapshot = calendar(db)
    if not snapshot or not has_table(db, "portal_product_specs") or not has_table(db, "portal_promotions"):
        return Recommendation(f"我还没有能核对的{request.kind}规格和参考价格。可以先帮您看商品目录。", request)

    models = {item["title"] for item in catalogue_matches(db, message) if item["kind"] == request.kind}
    if len(models) == 1:
        request = replace(request, model=models.pop())
    if request == previous and request.last_skus and not SHOPPING.search(message):
        return ask_next_preference(request)

    focus = request.focus
    available = list(candidates(db, request, snapshot))
    requirements = [request.model or request.kind] + ([request.brand] if request.brand and not request.model else [])
    if request.budget is not None:
        requirements.append(f"预算 ¥{money(request.budget)} 以内")
    requirements.extend(f"{METRICS[key][0]}至少 {minimum} {METRICS[key][2]}" for key, minimum in request.minimums.items())
    requirements.extend(f"{METRICS[key][0]}超过 {value} {METRICS[key][2]}" for key, value in request.above.items())
    summary = "、".join(requirements)
    if not available:
        question = ("您希望保留预算，还是优先满足容量要求？"
                    if request.budget is not None and (request.above or request.minimums)
                    else "您想调整哪个条件？")
        return Recommendation(f"按「{summary}」暂时没有同时满足的商品。{question}", replace(request, last_skus=()))

    size = lambda item: item["values"].get(focus, 0)
    target = LARGE_TARGET.get(focus) if request.larger and focus not in request.minimums and focus not in request.above else None
    enough = [item for item in available if target and size(item) >= target]
    if request.priority == "capacity" or (target and not enough):
        first = min(available, key=lambda item: (-size(item), item["price"], item["sku"]))
    else:
        first = min(enough or available, key=lambda item: (item["price"], -size(item), item["sku"]))
    alternate = [item for item in available if item["title"] != first["title"]]
    extra_capacity = [item for item in alternate if size(item) > size(first)]
    lower_cost = [item for item in alternate if item["price"] < first["price"]]
    alternatives = (lower_cost or extra_capacity) if request.priority == "value" else (extra_capacity or lower_cost)
    other = min(alternatives,
                key=lambda item: (item["price"], -size(item), item["sku"]), default=None)

    label, _, unit = METRICS[focus] if focus else (None, (), "")
    intro = f"按「{summary}」帮您挑了这些。"
    if target and enough:
        intro += f"我先按{label}至少 {target} {unit} 理解，再从符合的款里找价格合适的。"
    elif target:
        intro += f"在当前条件下暂时没有达到 {target} {unit} 的款，下面是容量最接近的。"

    def describe(item):
        fields = []
        for metric in dict.fromkeys((focus, *request.minimums, *request.above)):
            if item["values"].get(metric):
                field_label, _, field_unit = METRICS[metric]
                fields.append(f"{field_label} {item['values'][metric]} {field_unit}")
        fields.append(("模拟活动价" if item["activity"] else "模拟参考价") + f" ¥{money(item['price'])}")
        return f"{item['title']}（{item['sku']}），" + "，".join(fields) + "。"

    lines = [intro, "首选 " + describe(first)]
    if other:
        price_gap = other["price"] - first["price"]
        size_gap = size(other) - size(first)
        differences = []
        if size_gap:
            differences.append(f"{label}{'多' if size_gap > 0 else '少'} {abs(size_gap)} {unit}")
        if price_gap:
            differences.append(f"{'贵' if price_gap > 0 else '便宜'} ¥{money(abs(price_gap))}")
        lines.append("备选 " + describe(other) + ("和首选相比，" + "，".join(differences) + "。" if differences else ""))
    if request.above and request.budget is None:
        lines.append("如果您有价格上限，可以告诉我，我会保留容量要求继续筛选。")
    else:
        lines.append("还可以说「再便宜一点」或告诉我具体预算，我会按新条件重选。")
    skus = (first["sku"], other["sku"]) if other else (first["sku"],)
    request = replace(request, last_price=first["price"], last_measure=size(first) or None, last_skus=skus)
    return Recommendation("\n\n".join(lines), request, skus)
