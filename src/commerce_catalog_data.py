"""Keep 300 catalogue SKUs and choose 20 original orders for each."""

import argparse
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from itertools import groupby
from pathlib import Path

from commerce_data import POLICIES, build_dataset, source_sample
from logistics import LOCAL_TIME


SPEC_RULES = (
    (r"iPhone|Mate \d|Pura |Redmi K|Xiaomi 14", "手机",
     (("芯片型号", ("演示芯片 P1", "演示芯片 P2", "演示芯片 P3")),
      ("芯片制程", ("4 nm", "5 nm", "6 nm")), ("屏幕尺寸", ("6.1 英寸", "6.4 英寸", "6.7 英寸")),
      ("机身尺寸", ("149.1 × 71.5 × 8.1 mm", "156.0 × 74.0 × 8.4 mm", "162.0 × 76.4 × 8.8 mm")))),
    (r"MacBook|MateBook|Book Air", "笔记本",
     (("处理器", ("演示芯片 L1", "演示芯片 L2")), ("屏幕", ("13.3 英寸", "14.0 英寸", "15.6 英寸")),
      ("内存", ("16 GB", "24 GB", "32 GB")), ("固态存储", ("512 GB", "1 TB")))),
    (r"iPad", "平板电脑", (("处理器", ("演示芯片 T1", "演示芯片 T2")), ("屏幕", ("10.9 英寸", "11 英寸")),
      ("存储", ("128 GB", "256 GB")), ("机身厚度", ("6.0 mm", "6.4 mm")))),
    (r"AirPods", "无线耳机", (("型式", ("入耳式",)), ("连续播放", ("5 小时", "6 小时", "7 小时")),
      ("充电接口", ("USB-C",)), ("盒体重量", ("46 g", "49 g", "52 g")))),
    (r"香薰", "香薰机", (("模拟香型", ("白茶", "雪松", "柑橘", "薰衣草")), ("水箱容积", ("100 mL", "150 mL", "200 mL", "300 mL")),
      ("单次运行", ("3 小时", "4 小时", "6 小时")), ("档位", ("间歇 / 连续", "低雾 / 高雾")))),
    (r"净化器", "空气净化器", (("滤芯类型", ("复合滤芯", "活性炭复合滤芯")), ("参考适用面积", ("20 ㎡", "35 ㎡", "45 ㎡")),
      ("机身高度", ("46 cm", "53 cm", "58 cm")), ("风量档位", ("3 档", "4 档")))),
    (r"马桶盖", "智能马桶盖", (("外形", ("短圆形", "长圆形")), ("座圈档位", ("3 档", "4 档")),
      ("供电规格", ("220 V",)), ("示例尺寸", ("48 × 38 cm", "51 × 39 cm")))),
    (r"四件套", "床品套装", (("面料", ("全棉", "棉混纺")), ("适用床宽", ("1.5 m", "1.8 m")),
      ("配色", ("米白", "青灰", "浅蓝")), ("件数", ("4 件",)))),
    (r"收纳盒", "收纳盒", (("材质", ("PP", "PET")), ("容积", ("5 L", "12 L", "20 L")),
      ("外形尺寸", ("28 × 19 × 11 cm", "36 × 25 × 16 cm")), ("开合方式", ("翻盖", "抽屉")))),
    (r"湿巾|柔巾", "清洁巾", (("材质", ("植物纤维", "棉纤维")), ("单张尺寸", ("150 × 180 mm", "160 × 200 mm")),
      ("每包数量", ("60 抽", "80 抽", "100 抽")), ("包装", ("袋装", "便携装")))),
    (r"浴巾", "浴巾", (("面料", ("纯棉", "棉纱布")), ("尺寸", ("70 × 140 cm", "80 × 150 cm")),
      ("克重", ("350 g/㎡", "420 g/㎡", "500 g/㎡")), ("颜色", ("奶白", "浅灰", "雾蓝")))),
    (r"Air Jordan|Dunk|跑鞋", "鞋类", (("尺码", ("EU 39", "EU 40", "EU 42", "EU 43")), ("鞋面", ("网布", "合成革", "织物")),
      ("外底", ("橡胶", "橡胶复合材料")), ("配色", ("黑白", "灰蓝", "白绿")))),
    (r"羽毛球拍", "羽毛球拍", (("拍框", ("复合碳纤维", "铝合金")), ("重量", ("83 g", "88 g", "92 g")),
      ("平衡点", ("285 mm", "295 mm", "300 mm")), ("手柄", ("G4", "G5")))),
    (r"T恤|卫衣|羽绒服|牛仔裤", "服装", (("尺码", ("S", "M", "L", "XL")), ("颜色", ("奶白", "深灰", "墨色", "浅蓝")),
      ("版型", ("标准", "宽松")), ("穿着季节", ("春秋", "夏季", "冬季")))),
    (r"精华|面霜|粉底液|眼影|唇釉|口红|蜜粉", "美妆与护肤",
     (("包装", ("小样盒装", "正装盒装")), ("质地", ("清透型", "柔润型", "柔雾型")), ("规格", ("标准装", "便携装")),
      ("批次标识", ("演示批次 A", "演示批次 B", "演示批次 C")))),
    (r"果汁|东方树叶|矿泉水|酸奶|牛奶", "饮品与乳品",
     (("净含量", ("250 mL", "330 mL", "500 mL")), ("包装", ("单瓶", "6 瓶装", "12 瓶装")),
      ("口味版本", ("标准口味", "经典口味")), ("包装形态", ("瓶装", "纸盒装")))),
    (r"坚果|碧根果|芒果干|奶酪棒", "零食",
     (("净含量", ("100 g", "150 g", "200 g", "250 g")), ("包装", ("袋装", "盒装")),
      ("分装形式", ("独立小袋", "整袋")), ("口味版本", ("原味", "轻甜", "经典口味")))),
)


def specifications(title, sku):
    for pattern, kind, fields in SPEC_RULES:
        if re.search(pattern, title, re.IGNORECASE):
            seed = int(sku.split("-")[-1])
            return {"sku": sku, "kind": kind, "attributes": {
                label: options[(seed + index * 17) % len(options)]
                for index, (label, options) in enumerate(fields)
            }}
    raise ValueError(f"没有适配该商品的模拟规格方案：{title}")


def choose_catalogue(source, previous):
    # The prior generator assigned these identifiers in the order a product first appeared.
    origins = dict.fromkeys(row["product_id"] for row, _ in source_sample(source, 200))
    old_skus = {origin: f"SKU-{index:03}" for index, origin in enumerate(origins, 1)}
    previous_rows = {row["product_id"]: row for row in previous.execute("SELECT * FROM portal_policies")}
    if set(old_skus.values()) != previous_rows.keys() or len(previous_rows) != 998:
        raise ValueError("来源商品与原 998 个演示编号无法完整对应")
    limits = {(row["product_id"], row["product_name"], row["category"]) for row in source.execute("""
        SELECT product_id,product_name,category FROM purchased_orders
        WHERE CAST(price AS REAL)>0 GROUP BY product_id,product_name,category HAVING count(*)>=20
    """)}
    by_category = {name: defaultdict(list) for name in POLICIES}
    for origin, sku in old_skus.items():
        row = previous_rows[sku]
        if (origin, row["title"], row["category"]) in limits:
            by_category[row["category"]][row["title"]].append(origin)

    catalogue = {}
    for titles in by_category.values():
        # Round-robin across names so every model is retained before adding more SKUs of a model.
        chosen = [group[index] for index in range(max(map(len, titles.values())))
                  for _, group in sorted(titles.items()) if index < len(group)][:60]
        if len(chosen) != 60:
            raise ValueError("品类的可用商品不足 60 个")
        for origin in chosen:
            sku = old_skus[origin]
            row = previous_rows[sku]
            catalogue[origin] = {**specifications(row["title"], sku), "title": row["title"], "category": row["category"]}
    return catalogue


def sample_orders(source, catalogue, as_of):
    target_start, target_end = date(2025, 1, 1), as_of - timedelta(days=7)
    if target_end <= target_start:
        raise ValueError("演示日期应晚于 2025 年 1 月")
    earliest, latest = (datetime.fromisoformat(value).date() for value in source.execute(
        "SELECT min(order_time),max(order_time) FROM purchased_orders").fetchone())
    source_days = (latest - earliest).days
    target_days = (target_end - target_start).days
    parameters = ", ".join("?" for _ in catalogue)
    orders = source.execute(f"""
        SELECT order_id,user_id,product_id,product_name,brand,category,quantity,price,order_status,order_time
        FROM purchased_orders WHERE product_id IN ({parameters}) AND CAST(price AS REAL)>0
        ORDER BY product_id,order_time,order_id
    """, tuple(catalogue))
    sample = []
    for origin, group in groupby(orders, key=lambda row: row["product_id"]):
        product = catalogue[origin]
        rows = [row for row in group if (row["product_name"], row["category"]) == (product["title"], product["category"])]
        if len(rows) < 20:
            raise ValueError("来源商品可用订单不足 20 笔")
        for index in range(20):
            row = rows[index * (len(rows) - 1) // 19]
            time = datetime.fromisoformat(row["order_time"])
            day = target_start + timedelta(days=(time.date() - earliest).days * target_days // source_days)
            sample.append((row, datetime.combine(day, time.time(), LOCAL_TIME)))
    if len(sample) != 6000:
        raise ValueError("商品订单抽样不足 6,000 笔")
    return sorted(sample, key=lambda entry: (entry[1], entry[0]["order_id"]))


def data(source_path, catalogue_path, as_of):
    with closing(sqlite3.connect(source_path.resolve().as_uri() + "?mode=ro", uri=True)) as source:
        with closing(sqlite3.connect(catalogue_path.resolve().as_uri() + "?mode=ro", uri=True)) as previous:
            source.row_factory = previous.row_factory = sqlite3.Row
            catalogue = choose_catalogue(source, previous)
            return sample_orders(source, catalogue, as_of), catalogue


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--catalogue", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    sample, catalogue = data(args.source, args.catalogue, args.as_of)
    build_dataset(sample, args.output, 800, catalogue)
    print((args.output / "summary.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
