"""本地环境自检脚本。

默认只检查依赖、应用导入和 SQLite，不下载 Embedding 模型，也不调用外部 LLM。
需要验证 LLM 网关时显式运行：``python test_env.py --check-llm``。
"""

from __future__ import annotations

import argparse
import os
import sys
from importlib.metadata import PackageNotFoundError, version


sys.path.insert(0, os.path.join(os.path.dirname(__file__), "backend"))


def check_package_group(name: str, packages: list[str], errors: list[str]) -> None:
    """检查一组发行包是否已安装，并输出可复现的版本信息。"""

    print(f"\n[{name}]")
    for package in packages:
        try:
            print(f"  OK {package}=={version(package)}")
        except PackageNotFoundError:
            message = f"{package} 未安装"
            errors.append(message)
            print(f"  FAIL {message}")


def check_application_import(errors: list[str]) -> None:
    """导入应用并确认核心路由已注册，不触发模型加载。"""

    print("\n[应用导入]")
    try:
        from main import app

        paths = {route.path for route in app.routes}
        required_paths = {
            "/health",
            "/api/v1/chat",
            "/api/v1/document/upload",
            "/api/v1/kb/stats",
        }
        missing = required_paths - paths
        if missing:
            raise RuntimeError(f"缺少路由: {sorted(missing)}")
        print(f"  OK FastAPI 应用可导入，已注册 {len(paths)} 条路由")
    except Exception as exc:
        errors.append(f"应用导入失败: {exc}")
        print(f"  FAIL {exc}")


def check_sqlite(errors: list[str]) -> None:
    """验证 SQLite schema 可以初始化和查询。"""

    print("\n[SQLite]")
    try:
        from core.deps import get_metadata_store

        store = get_metadata_store()
        if not store.ping():
            raise RuntimeError("SQLite ping 失败")
        stats = store.get_stats()
        print(
            "  OK "
            f"documents={stats.document_count}, "
            f"chunks={stats.chunk_count}, "
            f"sessions={stats.session_count}"
        )
    except Exception as exc:
        errors.append(f"SQLite 检查失败: {exc}")
        print(f"  FAIL {exc}")


def check_llm(errors: list[str]) -> None:
    """显式调用一次 LLM，不输出 API Key。"""

    print("\n[LLM]")
    try:
        from core.llm import get_llm

        response = get_llm().invoke("请只回复：连接成功")
        print(f"  OK {str(response.content)[:100]}")
    except Exception as exc:
        errors.append(f"LLM 调用失败: {exc}")
        print(f"  FAIL {exc}")


def main() -> int:
    parser = argparse.ArgumentParser(description="检查本地开发环境")
    parser.add_argument(
        "--check-llm",
        action="store_true",
        help="额外执行一次真实 LLM API 调用",
    )
    args = parser.parse_args()
    errors: list[str] = []

    print("=" * 60)
    print("Personal KB QA System - 环境检查")
    print("=" * 60)
    check_package_group(
        "Web",
        [
            "fastapi",
            "uvicorn",
            "pydantic",
            "pydantic-settings",
            "python-multipart",
        ],
        errors,
    )
    check_package_group(
        "LangChain",
        [
            "langchain-core",
            "langchain-openai",
            "langchain-chroma",
            "langchain-huggingface",
            "langchain-text-splitters",
        ],
        errors,
    )
    check_package_group(
        "Retrieval",
        [
            "chromadb",
            "sentence-transformers",
            "pypdf",
            "jieba",
            "rank-bm25",
        ],
        errors,
    )
    check_application_import(errors)
    check_sqlite(errors)
    if args.check_llm:
        check_llm(errors)

    print("\n" + "=" * 60)
    if errors:
        print(f"检查失败，共 {len(errors)} 项：")
        for index, error in enumerate(errors, start=1):
            print(f"  {index}. {error}")
        return 1

    print("检查通过。可运行：python run.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
