"""测试数据工厂：本地规则造数（无需外部服务），每批带 run 标记便于清理。

数据均为虚构测试数据（手机号段 199、邮箱 example.com），禁止用于真实业务。
"""
from __future__ import annotations
import random, string
from django.utils import timezone

_SURNAMES = ["张", "李", "王", "刘", "陈", "杨", "黄", "周", "吴", "徐"]
_GIVEN = ["伟", "芳", "娜", "敏", "静", "磊", "洋", "艳", "杰", "涛", "小明", "小红"]
_PRODUCTS = ["测试雨伞", "测试水杯", "测试笔记本", "测试耳机", "测试背包", "测试台灯"]
_CITIES = ["北京市朝阳区", "上海市浦东新区", "深圳市南山区", "杭州市西湖区", "成都市武侯区"]

def _suffix(rng: random.Random, n: int = 6) -> str:
    return "".join(rng.choices(string.digits, k=n))

def make_records(kind: str, count: int, seed: int | None = None) -> list[dict]:
    rng = random.Random(seed if seed is not None else timezone.now().timestamp())
    makers = {
        "user": lambda i: {
            "name": rng.choice(_SURNAMES) + rng.choice(_GIVEN),
            "phone": "199" + _suffix(rng, 8),
            "email": f"test{_suffix(rng)}@example.com",
            "password": "Test@123456",
        },
        "order": lambda i: {
            "order_no": "TEST" + _suffix(rng, 10),
            "amount": round(rng.uniform(1, 999), 2),
            "sku": "SKU-" + _suffix(rng, 5), "qty": rng.randint(1, 5),
        },
        "product": lambda i: {
            "name": rng.choice(_PRODUCTS) + _suffix(rng, 3),
            "price": round(rng.uniform(1, 499), 2), "stock": rng.randint(0, 500),
        },
        "address": lambda i: {
            "receiver": rng.choice(_SURNAMES) + rng.choice(_GIVEN),
            "phone": "199" + _suffix(rng, 8),
            "address": rng.choice(_CITIES) + f"测试路{_suffix(rng, 3)}号",
        },
    }
    maker = makers.get(kind)
    if maker is None:
        raise ValueError(f"不支持的数据类型 {kind}，可选：{sorted(makers)}")
    return [maker(i) for i in range(count)]

def new_run_id() -> str:
    return "run-" + timezone.now().strftime("%Y%m%d%H%M%S") + "-" + "".join(
        random.choices(string.ascii_lowercase + string.digits, k=4))
