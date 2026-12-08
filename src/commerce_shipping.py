"""Add the full simulated catalogue and Guangzhou delivery policies."""

import argparse
import json
import re
import shutil
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from commerce_catalog_data import specifications
from commerce_data import store_product_specs
from logistics import LOCAL_TIME
from partial_returns import money


ORIGIN = "广东广州"
POLICY_ROWS = (
    ("广东", 0, 1, 2), ("广西", 0, 2, 3), ("福建", 0, 2, 3), ("湖南", 0, 2, 3),
    ("江西", 0, 2, 3), ("浙江", 0, 2, 4), ("上海", 0, 2, 4), ("江苏", 0, 2, 4),
    ("安徽", 0, 2, 4), ("湖北", 0, 2, 4), ("河南", 0, 3, 4), ("山东", 0, 3, 5),
    ("北京", 0, 3, 5), ("天津", 0, 3, 5), ("河北", 0, 3, 5), ("山西", 0, 3, 5),
    ("重庆", 0, 3, 4), ("四川", 0, 3, 5), ("贵州", 0, 2, 4), ("云南", 0, 3, 5),
    ("陕西", 0, 3, 5), ("海南", 800, 3, 5), ("辽宁", 800, 4, 6), ("吉林", 1000, 4, 6),
    ("黑龙江", 1200, 5, 7), ("内蒙古", 1200, 5, 7), ("甘肃", 1000, 4, 6), ("宁夏", 1000, 4, 6),
    ("青海", 1500, 5, 8), ("新疆", 1800, 6, 9), ("西藏", 2200, 7, 10),
)
CITY_PROVINCES = {
    "广州": "广东", "深圳": "广东", "珠海": "广东", "南宁": "广西", "厦门": "福建", "福州": "福建",
    "长沙": "湖南", "南昌": "江西", "杭州": "浙江", "南京": "江苏", "合肥": "安徽", "武汉": "湖北",
    "郑州": "河南", "济南": "山东", "石家庄": "河北", "太原": "山西", "成都": "四川", "贵阳": "贵州",
    "昆明": "云南", "西安": "陕西", "海口": "海南", "沈阳": "辽宁", "长春": "吉林", "哈尔滨": "黑龙江",
    "呼和浩特": "内蒙古", "兰州": "甘肃", "银川": "宁夏", "西宁": "青海", "乌鲁木齐": "新疆", "拉萨": "西藏",
}
SCHEMA = """
CREATE TABLE portal_shipping_config(id INTEGER PRIMARY KEY CHECK(id=1), origin TEXT NOT NULL);
CREATE TABLE portal_shipping_policies(
    province TEXT PRIMARY KEY NOT NULL, fee_cents INTEGER NOT NULL CHECK(fee_cents>=0),
    min_days INTEGER NOT NULL CHECK(min_days>0), max_days INTEGER NOT NULL CHECK(max_days>=min_days));
CREATE TABLE portal_delivery_provinces(
    customer TEXT PRIMARY KEY REFERENCES portal_profiles(customer), province TEXT NOT NULL
        REFERENCES portal_shipping_policies(province));
"""
DESTINATIONS = {**{province: province for province, *_ in POLICY_ROWS}, **CITY_PROVINCES,
                **{location: location for location in ("香港", "澳门", "台湾", "海外", "国外")}}
DESTINATION_CLAUSE = re.compile(r"(?:寄到|发到|送到|发往|寄往|运到|收货地(?:是|为)?)(.+)")
SHIP_POLICY_INTENT = re.compile(
    r"包邮|运费|邮费|邮寄|配送|快递政策|物流政策|预计.{0,4}(?:到货|到达|送达|收到)"
    r"|(?:何时|几天|多久|什么时候).{0,5}(?:到货|到达|送达|收到)|(?:到货|到达|送达|收到).{0,3}(?:时间|多久)"
    r"|(?:几天|多久|什么时候)(?:能)?到(?:[吗？?。！!]|$)|寄到|发往|送到|发到|运到|时效"
)


def destination(message):
    # When both cities appear, the clause after the destination phrase wins.
    target = DESTINATION_CLAUSE.search(message)
    text = target[1] if target else re.sub(r"从(?:广东省?)?广州(?:市)?(?:发货)?", "", message)
    matches = [(text.rfind(name), province) for name, province in DESTINATIONS.items() if name in text]
    return max(matches)[1] if matches else None


def quote(db, customer, message, order_id=None, as_of=None):
    own = db.execute("SELECT province FROM portal_delivery_provinces WHERE customer=?", (customer,)).fetchone()
    requested = destination(message)
    if not requested and DESTINATION_CLAUSE.search(message):
        return "请提供可核对的目的省份，例如「寄到广东包邮吗」。"
    province = requested or (own["province"] if own else None)
    if not province:
        return "请选择目的省份，例如「寄到广东包邮吗」。"
    policy = db.execute("SELECT * FROM portal_shipping_policies WHERE province=?", (province,)).fetchone()
    if not policy:
        return f"{province}暂无模拟配送政策，请联系售后核实。"
    origin = db.execute("SELECT origin FROM portal_shipping_config WHERE id=1").fetchone()[0]
    fee = "包邮" if not policy["fee_cents"] else f"不包邮，模拟运费 ¥{money(policy['fee_cents'])}"
    response = f"从{origin}发往{province}，{fee}。出库后预计 {policy['min_days']}–{policy['max_days']} 个自然日送达。"
    if not order_id or not own or own["province"] != province:
        return response + "以上为模拟配送政策。"
    ship = db.execute("""SELECT o.status,e.happened_at
        FROM orders o LEFT JOIN logistics_events e ON e.order_id=o.id AND e.kind='dispatch'
        WHERE o.id=? AND o.customer=?""", (order_id, customer)).fetchone()
    if not ship:
        return response
    if ship["status"] == "已签收":
        return response + "该单的模拟物流记录已签收。"
    if ship["status"] == "已取消":
        return response + "该单已取消，暂无到货计划。"
    if ship["happened_at"] is None:
        return response + "该单暂无出库节点，具体到货日期待出库后估算。"
    dispatched = datetime.fromtimestamp(ship["happened_at"], LOCAL_TIME).date()
    earliest = dispatched + timedelta(days=policy["min_days"])
    latest = dispatched + timedelta(days=policy["max_days"])
    if as_of and latest < date.fromisoformat(as_of):
        return response + f"该单原模拟到货窗口为 {earliest} 至 {latest}，窗口已过，需结合物流核实。"
    return response + f"该单模拟预计到货日期为 {earliest} 至 {latest}。"


def build(source, output):
    if output.exists():
        raise FileExistsError("请指定新的演示数据目录")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".commerce-shipping-", dir=output.parent) as temporary:
        stage = Path(temporary) / "portal"
        stage.mkdir()
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as base:
            with closing(sqlite3.connect(stage / "commerce.sqlite")) as db:
                base.backup(db)
                db.execute("PRAGMA foreign_keys=ON")
                db.executescript(SCHEMA)
                products = db.execute("SELECT product_id,title FROM portal_policies ORDER BY product_id").fetchall()
                buyers = db.execute("SELECT customer FROM portal_profiles ORDER BY customer").fetchall()
                with db:
                    store_product_specs(db, (specifications(title, sku) for sku, title in products))
                    db.execute("INSERT INTO portal_shipping_config VALUES(1,?)", (ORIGIN,))
                    db.executemany("INSERT INTO portal_shipping_policies VALUES (?,?,?,?)", POLICY_ROWS)
                    region_rows = [(customer, POLICY_ROWS[index % len(POLICY_ROWS)][0])
                                   for index, (customer,) in enumerate(buyers)]
                    db.executemany("INSERT INTO portal_delivery_provinces VALUES (?,?)", region_rows)
                    db.executemany("UPDATE portal_profiles SET address=? WHERE customer=?", (
                        (f"{province}演示区样例路 {index} 号（虚构地址）", customer)
                        for index, (customer, province) in enumerate(region_rows, 1)
                    ))
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("模拟配送数据库完整性检查失败")
                report = {"origin": ORIGIN, "products": len(products), "buyers": len(buyers),
                          "orders": db.execute("SELECT count(*) FROM orders").fetchone()[0],
                          "provinces": len(POLICY_ROWS), "free_shipping": sum(fee == 0 for _, fee, _, _ in POLICY_ROWS),
                          "paid_shipping": sum(fee > 0 for _, fee, _, _ in POLICY_ROWS)}
        shutil.copyfile(source.with_name("accounts.json"), stage / "accounts.json")
        (stage / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        stage.rename(output)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.output), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
