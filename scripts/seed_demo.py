"""生成演示工单数据。

用法（在项目根目录执行）：
    python scripts/seed_demo.py
    python scripts/seed_demo.py --reset

重复执行默认只补充缺失的演示工单，不会重复创建。
"""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from enterprise_knowledge_agent.core.logging import configure_logging  # noqa: E402
from enterprise_knowledge_agent.db.session import SessionLocal, init_db  # noqa: E402
from enterprise_knowledge_agent.demo.seed import seed_demo_data  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="初始化企业 IT 工单演示数据")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="先删除全部 DEMO- 演示工单，再重新生成",
    )
    args = parser.parse_args()

    configure_logging()
    init_db()

    with SessionLocal() as session:
        result = seed_demo_data(session, reset=args.reset)

    print("演示数据初始化完成：")
    print(f"  新建工单：{result.created}")
    print(f"  已存在跳过：{result.skipped}")
    print(f"  当前演示工单总数：{result.total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
