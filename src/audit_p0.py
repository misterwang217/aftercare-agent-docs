"""Read-only P0 audit. Output contains aggregate counts and source hashes."""

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path


def rows(path, encoding):
    with path.open(encoding=encoding, newline="") as stream:
        yield from csv.DictReader(stream)


def identifier(row, name):
    return (row.get(name) or "").strip()


def number(row, name):
    try:
        result = Decimal(identifier(row, name))
        return result if result.is_finite() else None
    except InvalidOperation:
        return None


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def purchased(data):
    users_path, orders_path = data / "user.csv", data / "order.csv"
    users = Counter(identifier(row, "user_id") for row in rows(users_path, "gb18030"))
    counts = Counter()
    frequencies = Counter()
    customers = defaultdict(set)
    quantities = Counter()
    order_users = defaultdict(set)
    order_products = Counter()
    day_min = day_max = None
    for row in rows(orders_path, "utf-8-sig"):
        oid, uid, product = (identifier(row, key) for key in ("order_id", "user_id", "product_id"))
        counts["rows"] += 1
        frequencies[oid] += 1
        for key in ("order_id", "user_id", "product_id", "quantity", "amount", "order_time", "brand", "category"):
            counts[f"empty_{key}"] += not identifier(row, key)
        hits = users.get(uid, 0) if uid else 0
        counts["rows_unique_customer" if hits == 1 else "rows_ambiguous_customer" if hits else "rows_unmatched_customer"] += 1
        if oid and uid:
            order_users[oid].add(uid)
            if hits == 1:
                customers[uid].add(oid)
        if oid and product:
            order_products[(oid, product)] += 1
        quantity, amount, price = [number(row, key) for key in ("quantity", "amount", "price")]
        if quantity is not None and quantity > 0 and quantity == quantity.to_integral_value():
            if oid:
                quantities[oid] += int(quantity)
            if amount is not None and price is not None:
                counts["amount_price_comparable"] += 1
                counts["amount_equals_qty_times_price"] += amount == quantity * price
        else:
            counts["invalid_quantity"] += 1
        counts["invalid_or_negative_amount"] += amount is None or amount < 0
        try:
            day = datetime.fromisoformat(identifier(row, "order_time")).date()
        except ValueError:
            counts["non_iso_order_time"] += 1
        else:
            counts["iso_order_time"] += 1
            counts["order_time_with_clock"] += len(identifier(row, "order_time")) > 10
            counts["order_time_with_offset"] += datetime.fromisoformat(identifier(row, "order_time")).tzinfo is not None
            day_min = day if day_min is None else min(day, day_min)
            day_max = day if day_max is None else max(day, day_max)
    blank_users = users.pop("", 0)
    unique_orders = len(frequencies) - ("" in frequencies)
    counts.update(
        customer_rows=sum(users.values()) + blank_users,
        blank_customer_rows=blank_users,
        distinct_nonblank_customer_ids=len(users),
        repeated_customer_ids=sum(count > 1 for count in users.values()),
        repeated_customer_extra_rows=sum(count - 1 for count in users.values()),
        distinct_orders=unique_orders,
        repeated_order_ids=sum(bool(oid) and count > 1 for oid, count in frequencies.items()),
        repeated_order_product_keys=sum(count > 1 for count in order_products.values()),
        orders_with_multiple_customer_ids=sum(len(ids) > 1 for ids in order_users.values()),
        orders_with_unique_customer=sum(len(ids) == 1 and users.get(next(iter(ids)), 0) == 1
                                        for ids in order_users.values()),
        matched_customers_with_multiple_orders=sum(len(ids) > 1 for ids in customers.values()),
        orders_with_observed_quantity_above_one=sum(quantity > 1 for quantity in quantities.values()),
        amount_differs_from_qty_times_price=counts["amount_price_comparable"] - counts["amount_equals_qty_times_price"],
    )
    return {
        **counts, "order_date_min": str(day_min), "order_date_max": str(day_max),
        "sha256": {path.name: sha(path) for path in (orders_path, users_path)},
    }


def mix(data, supplemental):
    def document(path):
        return json.loads(path.read_text(encoding="utf-8-sig"))

    orders, logistics = [document(data / f"{name}_database.json.txt") for name in ("order", "logistics")]
    counts = Counter()
    ids = set()
    order_ids, logistics_ids = set(), set()
    for scene in ("a", "l", "d"):
        path = (supplemental if scene == "d" else data) / f"eval_gt_{scene}.json"
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if not line.strip():
                continue
            case = json.loads(line)
            counts[f"scene_{scene}"] += 1
            ids.add((scene, case["task_id"]))
            ref = case.get("database") or {}
            oid, lid = str(ref.get("order_id") or ""), str(ref.get("logistics_id") or "")
            if oid not in orders:
                continue
            counts["linked_order_cases"] += 1
            order_ids.add(oid)
            counts["linked_paid_time_present"] += bool(orders[oid].get("pay_time"))
            counts["linked_order_state_present"] += bool(orders[oid].get("order_state"))
            shipment = logistics.get(lid, {})
            if str(shipment.get("order_id") or "") == oid:
                counts["linked_logistics_cases"] += 1
                logistics_ids.add(lid)
                counts["linked_delivered_with_logistics_time"] += (
                    shipment.get("logistics_state") == "已签收" and bool(shipment.get("logistics_time"))
                )
    simulation = supplemental / "simulated_orders_100.json"
    simulated = document(simulation) if simulation.is_file() else None
    simulated_cases = simulated.get("cases", []) if isinstance(simulated, dict) else simulated or []
    return {
        **counts, "source_orders": len(orders), "source_logistics": len(logistics),
        "source_case_keys": len(ids), "distinct_task_ids": len({item[1] for item in ids}),
        "distinct_linked_orders": len(order_ids), "distinct_linked_logistics": len(logistics_ids),
        "simulation_kind": type(simulated).__name__ if simulated is not None else None,
        "simulation_keys": list(simulated) if isinstance(simulated, dict) else None,
        "simulation_rows": len(simulated_cases),
        "simulation_distinct_ids": len({row["case_id"] for row in simulated_cases}),
        "simulation_single_item": sum(row["replay_only"].get("selected_qty") == 1 for row in simulated_cases),
        "download_report_present": (supplemental / "download_report.json").is_file(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("数据"))
    parser.add_argument("--supplemental", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    text = json.dumps({"purchased": purchased(args.data), "mix_ecom": mix(args.data, args.supplemental or args.data)},
                      ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
