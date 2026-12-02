#!/usr/bin/env python3
"""Call the whitelisted Baobiao bid, contract, and planned-project APIs."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


OPERATIONS = {
    "bid-search": "searchProjectApi",
    "bid-by-number": "getProjectByProjectNumber",
    "bid-structure-detail": "getZTBStructreDetail",
    "bid-content-detail": "getZTBProjectDetail",
    "bid-files": "getZTBProjectFiles",
    "collect-url": "getCollectUrl",
    "contract-search": "searchProjectContactApi",
    "planned-search": "searchNZJProjectApi",
    "planned-detail": "getNZJProjectDetail",
    "planned-files": "getNZJProjectFileList",
}

REQUIRED_FIELDS = {
    "bid-search": ("startDate", "endDate", "pageId", "pageNumber", "searchType"),
    "bid-by-number": ("projectNumber",),
    "bid-structure-detail": ("id", "publishTime"),
    "bid-content-detail": ("id", "publishTime"),
    "bid-files": ("projectId", "publishTime"),
    "collect-url": ("id", "publishTime"),
    "contract-search": ("startDate", "endDate", "pageId", "pageNumber", "searchType"),
    "planned-search": ("startDate", "endDate", "pageId", "pageNumber", "searchType"),
    "planned-detail": ("id", "publishtime"),
    "planned-files": ("projectId", "projectTypeID", "publishTime"),
}

PAGE_LIMITS = {
    "bid-search": 50,
    "contract-search": 100,
    "planned-search": 50,
}


class InputError(ValueError):
    pass


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "调用世舶招中标、合同和拟在建接口。API Key 默认从 "
            "BBIAO_API_KEY 环境变量读取。"
        )
    )
    parser.add_argument("operation", choices=sorted(OPERATIONS), help="白名单操作名")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--data-json", help="JSON 请求体字符串")
    source.add_argument("--data-file", help="JSON 请求体文件；传 - 表示从标准输入读取")
    parser.add_argument(
        "--base-url",
        default=None,
        help="服务地址；默认读取 BBIAO_SERVER_URL，未配置时使用官方地址",
    )
    parser.add_argument("--timeout", type=float, default=30.0, help="请求超时秒数，默认 30")
    parser.add_argument("--compact", action="store_true", help="输出紧凑 JSON")
    return parser.parse_args()


def load_payload(args: argparse.Namespace) -> dict[str, Any]:
    if args.data_json is not None:
        raw = args.data_json
    elif args.data_file == "-":
        raw = sys.stdin.read()
    else:
        raw = Path(args.data_file).read_text(encoding="utf-8-sig")

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise InputError(f"请求体不是有效 JSON：{exc.msg}（位置 {exc.pos}）") from exc

    if not isinstance(payload, dict):
        raise InputError("请求体必须是 JSON 对象。")
    return payload


def validate_payload(operation: str, payload: dict[str, Any]) -> None:
    missing = [name for name in REQUIRED_FIELDS[operation] if name not in payload]
    if missing:
        raise InputError("缺少必填参数：" + ", ".join(missing))

    if operation in PAGE_LIMITS:
        page_number = payload.get("pageNumber")
        if isinstance(page_number, bool) or not isinstance(page_number, int):
            raise InputError("pageNumber 必须是整数。")
        if page_number < 0 or page_number > PAGE_LIMITS[operation]:
            raise InputError(
                f"{operation} 的 pageNumber 必须在 0 到 {PAGE_LIMITS[operation]} 之间。"
            )

        page_id = payload.get("pageId")
        if isinstance(page_id, bool) or not isinstance(page_id, int) or page_id < 1:
            raise InputError("pageId 必须是大于等于 1 的整数。")

    if operation == "planned-files" and payload.get("projectTypeID") != 2:
        raise InputError("拟在建附件接口的 projectTypeID 必须固定为 2。")


def build_base_url(cli_value: str | None) -> str:
    raw = cli_value or os.environ.get("BBIAO_SERVER_URL") or "https://gate.gov-bid.com"
    base = raw.strip().rstrip("/")
    if not base:
        raise InputError("服务地址不能为空。")
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise InputError("服务地址必须是有效的 HTTP 或 HTTPS 地址。")
    if not base.endswith("/outer-gateway"):
        base += "/outer-gateway"
    return base


def call_api(
    operation: str,
    payload: dict[str, Any],
    api_key: str,
    base_url: str,
    timeout: float,
) -> Any:
    endpoint = OPERATIONS[operation]
    query = urllib.parse.urlencode({"key": api_key})
    url = f"{base_url}/bid/{endpoint}?{query}"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8-sig", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8-sig", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}：{detail or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"网络请求失败：{exc.reason}") from exc

    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"接口未返回有效 JSON：{raw[:500]}") from exc


def main() -> int:
    configure_stdio()
    args = parse_args()
    api_key = os.environ.get("BBIAO_API_KEY", "").strip()
    if not api_key:
        print("错误：未找到环境变量 BBIAO_API_KEY。", file=sys.stderr)
        return 2
    if args.timeout <= 0:
        print("错误：timeout 必须大于 0。", file=sys.stderr)
        return 2

    try:
        payload = load_payload(args)
        validate_payload(args.operation, payload)
        result = call_api(
            args.operation,
            payload,
            api_key,
            build_base_url(args.base_url),
            args.timeout,
        )
    except (InputError, OSError, RuntimeError) as exc:
        safe_message = str(exc).replace(api_key, "***")
        print(f"错误：{safe_message}", file=sys.stderr)
        return 1

    if args.compact:
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
