"""可选的 DeepSeek 真实连通性检查。

只有在本机 .env 配置了 DEEPSEEK_API_KEY 时才可运行；脚本不会打印密钥。

    python scripts/check_agent_deepseek.py

若未配置 Key，会以明确信息退出，不会伪造成功结果。
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from enterprise_knowledge_agent.agent.exceptions import AgentError  # noqa: E402
from enterprise_knowledge_agent.agent.providers.deepseek import DeepSeekProvider  # noqa: E402
from enterprise_knowledge_agent.core.config import get_settings  # noqa: E402


def main() -> int:
    settings = get_settings()
    if not settings.agent_provider_configured:
        print("未配置 DEEPSEEK_API_KEY，跳过真实 API 检查（未验证）。")
        return 2
    provider = DeepSeekProvider(
        api_key=settings.deepseek_api_key.get_secret_value(),
        base_url=settings.deepseek_base_url,
        model=settings.deepseek_model,
        timeout_seconds=settings.agent_llm_timeout_seconds,
        max_retries=settings.agent_llm_max_retries,
    )
    try:
        result = provider.complete(
            [
                {"role": "system", "content": "你是连通性检查助手，只回答“连接正常”。"},
                {"role": "user", "content": "请回答：连接正常"},
            ]
        )
    except AgentError as exc:
        print(f"真实 API 检查失败：{exc.code} - {exc}")
        return 1
    print(f"provider={provider.name} model={provider.model}")
    print(f"finish_reason={result.finish_reason}")
    print(f"content={result.content}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
