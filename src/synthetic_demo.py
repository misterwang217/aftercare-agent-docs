"""Generate a local shopping and returns demo from fictional inputs."""

import argparse
from datetime import datetime
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from commerce_data import build_dataset
from commerce_shipping import build as add_shipping
from logistics import LOCAL_TIME
from return_demo import seed as seed_returns


def build(output):
    products = (
        ("phone", "iPhone 演示机", "3C电子", "1599.00"),
        ("laptop", "MateBook 演示机", "3C电子", "2199.00"),
        ("diffuser", "演示香薰机", "家居日用", "89.00"),
        ("shoes", "演示跑鞋", "服装鞋帽", "199.00"),
        ("snacks", "演示坚果礼盒", "食品生鲜", "69.00"),
        ("lotion", "演示保湿面霜", "美妆护肤", "59.00"),
    )
    ordered_at = datetime(2026, 12, 1, 9, tzinfo=LOCAL_TIME)
    sample = [
        ({
            "order_id": f"SIM-SOURCE-{index}",
            "user_id": f"SIM-BUYER-{index % 3 + 1}",
            "product_id": product,
            "product_name": title,
            "brand": "演示品牌",
            "category": category,
            "price": price,
            "quantity": 1,
            "order_status": "Delivered" if index % 2 else "Shipped",
        }, ordered_at)
        for index, (product, title, category, price) in enumerate(products, 1)
    ]
    if output.exists():
        raise FileExistsError(f"请选择新的演示目录：{output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".synthetic-", dir=output.parent) as temporary:
        root = Path(temporary)
        build_dataset(sample, root / "base", buyer_count=3)
        add_shipping(root / "base" / "commerce.sqlite", root / "shipping")
        stage = root / "demo"
        seed_returns(root / "shipping" / "commerce.sqlite", stage / "commerce.sqlite")
        copyfile(root / "shipping" / "accounts.json", stage / "accounts.json")
        stage.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        build(args.output)
    except FileExistsError as error:
        parser.error(str(error))
    print(f"演示数据库与生成的账号凭证位于 {args.output}")


if __name__ == "__main__":
    main()
