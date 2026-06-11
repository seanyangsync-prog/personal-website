from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import smtplib
import ssl
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - dotenv is optional
    load_dotenv = None


APP_TZ = ZoneInfo("Asia/Shanghai")
ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = ROOT / "funds_config.json"
PREVIEW_HTML_PATH = ROOT / "daily_report_preview.html"
REPORT_JSON_PATH = ROOT / "daily_report_data.json"

EASTMONEY_FUND_URL = "https://fundgz.1234567.com.cn/js/{code}.js?rt={ts}"

FALLBACK_TOPICS = [
    {"rank": 1, "name": "AI 算力", "heat": 98, "source": "fallback"},
    {"rank": 2, "name": "半导体", "heat": 94, "source": "fallback"},
    {"rank": 3, "name": "低空经济", "heat": 91, "source": "fallback"},
    {"rank": 4, "name": "创新药", "heat": 88, "source": "fallback"},
    {"rank": 5, "name": "黄金", "heat": 86, "source": "fallback"},
    {"rank": 6, "name": "红利资产", "heat": 82, "source": "fallback"},
    {"rank": 7, "name": "新能源汽车", "heat": 79, "source": "fallback"},
    {"rank": 8, "name": "机器人", "heat": 76, "source": "fallback"},
    {"rank": 9, "name": "券商", "heat": 73, "source": "fallback"},
    {"rank": 10, "name": "港股科技", "heat": 70, "source": "fallback"},
]


@dataclass(slots=True)
class FundPosition:
    code: str
    name: str
    amount: float
    note: str = ""


@dataclass(slots=True)
class FundQuote:
    code: str
    name: str
    amount: float
    change_percent: float
    daily_profit: float
    estimated_value: float
    net_value: str
    quote_time: str
    status: str


def getenv(name: str, default: str = "") -> str:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def load_environment() -> None:
    if load_dotenv:
        load_dotenv(ROOT / ".env")


def load_config(path: Path) -> dict[str, Any] | list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(
            f"找不到配置文件：{path}。请先从前端导出 funds_config.json，或复制 funds_config.example.json。"
        )

    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return data
    if not isinstance(data, dict) or "funds" not in data or not isinstance(data["funds"], list):
        raise ValueError("配置文件必须是前端导出的基金数组，或包含 funds 数组的对象。")
    return data


def parse_positions(config: dict[str, Any] | list[dict[str, Any]]) -> list[FundPosition]:
    positions: list[FundPosition] = []
    fund_items = config if isinstance(config, list) else config.get("funds", [])
    for item in fund_items:
        code = str(item.get("code", "")).strip()
        if not code:
            continue
        positions.append(
            FundPosition(
                code=code,
                name=str(item.get("name", code)).strip() or code,
                amount=float(item.get("amount", 0) or 0),
                note=str(item.get("note", "")).strip(),
            )
        )
    if not positions:
        raise ValueError("配置文件中没有有效基金持仓。")
    return positions


async def fetch_fund_quote(session: aiohttp.ClientSession, position: FundPosition) -> FundQuote:
    url = EASTMONEY_FUND_URL.format(code=position.code, ts=int(time.time() * 1000))
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=12)) as response:
            response.raise_for_status()
            text = await response.text(encoding="utf-8", errors="ignore")
    except Exception as exc:
        return FundQuote(
            code=position.code,
            name=position.name,
            amount=position.amount,
            change_percent=0.0,
            daily_profit=0.0,
            estimated_value=position.amount,
            net_value="-",
            quote_time="-",
            status=f"fetch_failed: {exc.__class__.__name__}",
        )

    match = re.search(r"jsonpgz\((.*)\);?$", text)
    if not match:
        return FundQuote(
            code=position.code,
            name=position.name,
            amount=position.amount,
            change_percent=0.0,
            daily_profit=0.0,
            estimated_value=position.amount,
            net_value="-",
            quote_time="-",
            status="parse_failed",
        )

    payload = json.loads(match.group(1))
    change_percent = float(payload.get("gszzl") or 0)
    daily_profit = round(position.amount * change_percent / 100, 2)
    estimated_value = round(position.amount + daily_profit, 2)
    return FundQuote(
        code=position.code,
        name=payload.get("name") or position.name,
        amount=position.amount,
        change_percent=change_percent,
        daily_profit=daily_profit,
        estimated_value=estimated_value,
        net_value=str(payload.get("gsz") or payload.get("dwjz") or "-"),
        quote_time=str(payload.get("gztime") or payload.get("jzrq") or "-"),
        status="ok",
    )


async def fetch_all_fund_quotes(positions: list[FundPosition]) -> list[FundQuote]:
    headers = {
        "User-Agent": "Mozilla/5.0 AssetNexus/1.0",
        "Referer": "https://fund.eastmoney.com/",
    }
    async with aiohttp.ClientSession(headers=headers) as session:
        tasks = [fetch_fund_quote(session, position) for position in positions]
        return await asyncio.gather(*tasks)


def normalize_topic_item(item: Any, rank: int) -> dict[str, Any] | None:
    if isinstance(item, str):
        name = item.strip()
        heat = max(100 - rank * 3, 1)
    elif isinstance(item, dict):
        name = str(
            item.get("name")
            or item.get("title")
            or item.get("keyword")
            or item.get("symbol")
            or item.get("topic")
            or ""
        ).strip()
        heat = item.get("heat") or item.get("hot") or item.get("score") or item.get("rank_score") or 0
    else:
        return None

    if not name:
        return None
    try:
        heat_value = float(heat)
    except (TypeError, ValueError):
        heat_value = max(100 - rank * 3, 1)

    return {"rank": rank, "name": name[:32], "heat": round(heat_value, 2), "source": "api"}


async def fetch_hot_topics_from_endpoint(session: aiohttp.ClientSession, endpoint: str) -> list[dict[str, Any]]:
    async with session.get(endpoint, timeout=aiohttp.ClientTimeout(total=15)) as response:
        response.raise_for_status()
        content_type = response.headers.get("content-type", "")
        if "json" in content_type:
            payload = await response.json(content_type=None)
        else:
            payload = json.loads(await response.text())

    if isinstance(payload, dict):
        for key in ("data", "list", "items", "result", "topics"):
            if isinstance(payload.get(key), list):
                payload = payload[key]
                break

    if not isinstance(payload, list):
        return []

    topics: list[dict[str, Any]] = []
    for index, item in enumerate(payload, start=1):
        topic = normalize_topic_item(item, index)
        if topic:
            topics.append(topic)
        if len(topics) >= 10:
            break
    return topics


async def fetch_hot_topics() -> list[dict[str, Any]]:
    endpoint = getenv("HOT_TOPICS_ENDPOINT")
    if not endpoint:
        return FALLBACK_TOPICS

    headers = {"User-Agent": "Mozilla/5.0 AssetNexus/1.0"}
    try:
        async with aiohttp.ClientSession(headers=headers) as session:
            topics = await fetch_hot_topics_from_endpoint(session, endpoint)
            return topics[:10] if topics else FALLBACK_TOPICS
    except Exception:
        return FALLBACK_TOPICS


def local_market_summary(topics: list[dict[str, Any]], quotes: list[FundQuote]) -> str:
    names = "、".join(topic["name"] for topic in topics[:6])
    total_profit = sum(item.daily_profit for item in quotes)
    avg_change = sum(item.change_percent for item in quotes) / max(len(quotes), 1)
    tone = "偏积极" if total_profit >= 0 else "偏谨慎"
    return (
        f"今日市场情绪整体{tone}，热点集中在{names}等方向。组合基金平均估算涨跌幅约为{avg_change:.2f}%，"
        f"当日估算盈亏为{total_profit:.2f}元。短线资金仍围绕高景气科技、资源避险和稳健红利轮动，"
        "建议避免单一热点过度集中，关注仓位纪律、估值位置和业绩兑现节奏。"
    )[:300]


async def generate_ai_summary(topics: list[dict[str, Any]], quotes: list[FundQuote]) -> str:
    api_key = getenv("AI_API_KEY")
    if not api_key:
        return local_market_summary(topics, quotes)

    api_base = getenv("AI_API_BASE", "https://api.deepseek.com/v1").rstrip("/")
    model = getenv("AI_MODEL", "deepseek-chat")
    endpoint = f"{api_base}/chat/completions"
    topic_text = "\n".join(f"{item['rank']}. {item['name']} 热度 {item['heat']}" for item in topics)
    total_profit = sum(item.daily_profit for item in quotes)
    total_value = sum(item.estimated_value for item in quotes)

    messages = [
        {
            "role": "system",
            "content": "你是专业但克制的中文金融资讯编辑。只做市场复盘，不做个股买卖建议。",
        },
        {
            "role": "user",
            "content": (
                "请基于以下今日金融投资热点，生成 300 字以内的中文市场情绪与热点复盘报告，"
                "要求言简意赅、风险中性、不要承诺收益。\n\n"
                f"热点：\n{topic_text}\n\n"
                f"用户组合今日估算盈亏：{total_profit:.2f} 元，总估算资产：{total_value:.2f} 元。"
            ),
        },
    ]

    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.35,
        "max_tokens": 420,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    try:
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.post(endpoint, json=payload, timeout=aiohttp.ClientTimeout(total=45)) as response:
                response.raise_for_status()
                data = await response.json()
        content = data["choices"][0]["message"]["content"].strip()
        return content[:300]
    except Exception:
        return local_market_summary(topics, quotes)


def format_money(value: float) -> str:
    return f"¥{value:,.2f}"


def change_color(value: float) -> str:
    if value > 0:
        return "#ff7b7b"
    if value < 0:
        return "#74e0a6"
    return "#d8dee9"


def render_email_html(quotes: list[FundQuote], topics: list[dict[str, Any]], summary: str) -> str:
    report_date = datetime.now(APP_TZ).strftime("%Y-%m-%d %H:%M")
    total_cost = sum(item.amount for item in quotes)
    total_profit = sum(item.daily_profit for item in quotes)
    total_value = sum(item.estimated_value for item in quotes)
    total_change = total_profit / total_cost * 100 if total_cost else 0

    rows_html = "\n".join(
        f"""
        <tr>
          <td>{escape(item.code)}</td>
          <td>{escape(item.name)}</td>
          <td>{format_money(item.amount)}</td>
          <td style="color:{change_color(item.change_percent)}">{item.change_percent:.2f}%</td>
          <td style="color:{change_color(item.daily_profit)}">{format_money(item.daily_profit)}</td>
          <td>{format_money(item.estimated_value)}</td>
          <td>{escape(item.quote_time)}</td>
        </tr>
        """
        for item in quotes
    )
    topics_html = "\n".join(
        f"""
        <li>
          <span class="rank">{item['rank']:02d}</span>
          <span>{escape(str(item['name']))}</span>
          <b>{escape(str(item['heat']))}</b>
        </li>
        """
        for item in topics
    )

    return f"""
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <style>
    body {{
      margin: 0;
      background: #07090f;
      color: #f7f1df;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, "Microsoft YaHei", sans-serif;
    }}
    .wrap {{
      max-width: 920px;
      margin: 0 auto;
      padding: 28px;
      background:
        radial-gradient(circle at 12% 0%, rgba(215,181,109,.18), transparent 28%),
        radial-gradient(circle at 82% 6%, rgba(53,211,255,.14), transparent 28%),
        linear-gradient(135deg, #0a0d15, #111827 55%, #080a10);
    }}
    .hero {{
      border: 1px solid rgba(215,181,109,.35);
      border-radius: 14px;
      padding: 26px;
      background: rgba(255,255,255,.045);
    }}
    .kicker {{ color: #d7b56d; letter-spacing: 4px; font-size: 12px; text-transform: uppercase; }}
    h1 {{ margin: 10px 0 6px; font-size: 28px; }}
    .muted {{ color: #9ca3af; }}
    .stats {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 12px;
      margin: 18px 0;
    }}
    .stat {{
      border: 1px solid rgba(255,255,255,.1);
      border-radius: 12px;
      padding: 16px;
      background: rgba(0,0,0,.18);
    }}
    .stat span {{ display: block; color: #9ca3af; font-size: 12px; }}
    .stat b {{ display: block; margin-top: 8px; font-size: 22px; }}
    .section {{
      margin-top: 18px;
      border: 1px solid rgba(255,255,255,.1);
      border-radius: 14px;
      padding: 20px;
      background: rgba(255,255,255,.04);
    }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th {{ color: #d7b56d; text-align: left; border-bottom: 1px solid rgba(215,181,109,.25); padding: 10px 8px; }}
    td {{ border-bottom: 1px solid rgba(255,255,255,.08); padding: 11px 8px; color: #e5e7eb; }}
    ol {{ padding: 0; margin: 0; list-style: none; display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; }}
    li {{ border: 1px solid rgba(255,255,255,.1); border-radius: 10px; padding: 10px; display: flex; justify-content: space-between; gap: 10px; }}
    .rank {{ color: #d7b56d; font-weight: 700; margin-right: 8px; }}
    .summary {{ line-height: 1.8; color: #f1f5f9; }}
    .risk {{ margin-top: 18px; color: #858b98; font-size: 12px; line-height: 1.7; }}
    @media (max-width: 720px) {{
      .stats, ol {{ grid-template-columns: 1fr; }}
      .wrap {{ padding: 14px; }}
      table {{ font-size: 12px; }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="hero">
      <div class="kicker">Asset Nexus Daily</div>
      <h1>个人资产追踪与金融热点日报</h1>
      <div class="muted">生成时间：{report_date}（北京时间）</div>
      <div class="stats">
        <div class="stat"><span>持仓本金</span><b>{format_money(total_cost)}</b></div>
        <div class="stat"><span>当日盈亏</span><b style="color:{change_color(total_profit)}">{format_money(total_profit)}</b></div>
        <div class="stat"><span>估算净值</span><b>{format_money(total_value)} <small style="color:{change_color(total_change)}">{total_change:.2f}%</small></b></div>
      </div>
    </div>

    <div class="section">
      <h2>资产盈亏明细</h2>
      <table>
        <thead>
          <tr>
            <th>代码</th><th>名称</th><th>本金</th><th>涨跌幅</th><th>盈亏</th><th>估算资产</th><th>时间</th>
          </tr>
        </thead>
        <tbody>{rows_html}</tbody>
      </table>
    </div>

    <div class="section">
      <h2>今日 Top 10 全网金融投资热度</h2>
      <ol>{topics_html}</ol>
    </div>

    <div class="section">
      <h2>市场情绪与热点复盘</h2>
      <div class="summary">{escape(summary)}</div>
    </div>

    <div class="risk">
      本邮件由自动化脚本生成，基金估值来自公开接口或缓存计算，可能存在延迟与误差；热点总结仅作信息整理，不构成投资建议。
    </div>
  </div>
</body>
</html>
"""


def send_email(to_email: str, subject: str, html: str) -> None:
    smtp_host = getenv("SMTP_HOST")
    smtp_port = int(getenv("SMTP_PORT", "465"))
    smtp_user = getenv("SMTP_USER")
    smtp_password = getenv("SMTP_PASSWORD")
    from_email = getenv("SMTP_FROM", smtp_user)

    if not all([smtp_host, smtp_user, smtp_password, from_email, to_email]):
        print("SMTP 配置不完整，已跳过邮件发送；可查看 daily_report_preview.html。")
        return

    message = MIMEMultipart("alternative")
    message["Subject"] = subject
    message["From"] = from_email
    message["To"] = to_email
    message.attach(MIMEText("你的邮箱客户端不支持 HTML，请查看网页版本日报。", "plain", "utf-8"))
    message.attach(MIMEText(html, "html", "utf-8"))

    if smtp_port == 465:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(smtp_host, smtp_port, context=context) as server:
            server.login(smtp_user, smtp_password)
            server.sendmail(from_email, [to_email], message.as_string())
    else:
        with smtplib.SMTP(smtp_host, smtp_port) as server:
            server.starttls(context=ssl.create_default_context())
            server.login(smtp_user, smtp_password)
            server.sendmail(from_email, [to_email], message.as_string())


async def build_report(config_path: Path) -> dict[str, Any]:
    config = load_config(config_path)
    positions = parse_positions(config)
    quotes = await fetch_all_fund_quotes(positions)
    topics = await fetch_hot_topics()
    summary = await generate_ai_summary(topics, quotes)
    html = render_email_html(quotes, topics, summary)

    to_email = getenv("EMAIL_TO")
    if not to_email and isinstance(config, dict):
        to_email = str(config.get("user_email", "")).strip()
    subject = f"个人资产与金融热点日报 {datetime.now(APP_TZ).strftime('%Y-%m-%d')}"
    PREVIEW_HTML_PATH.write_text(html, encoding="utf-8")
    REPORT_JSON_PATH.write_text(
        json.dumps(
            {
                "generated_at": datetime.now(APP_TZ).isoformat(),
                "to_email": to_email,
                "quotes": [asdict(quote) for quote in quotes],
                "topics": topics,
                "summary": summary,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    send_email(to_email=to_email, subject=subject, html=html)
    return {"quotes": quotes, "topics": topics, "summary": summary, "to_email": to_email}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="生成个人资产追踪与金融热点日报")
    parser.add_argument(
        "--config",
        default=getenv("FUNDS_CONFIG_PATH", str(DEFAULT_CONFIG_PATH)),
        help="持仓配置 JSON 文件路径，默认读取 funds_config.json",
    )
    return parser.parse_args()


async def async_main() -> None:
    load_environment()
    args = parse_args()
    result = await build_report(Path(args.config).expanduser().resolve())
    total_profit = sum(item.daily_profit for item in result["quotes"])
    print(f"日报生成完成：{len(result['quotes'])} 只基金，今日估算盈亏 {total_profit:.2f} 元。")
    print(f"预览文件：{PREVIEW_HTML_PATH}")


if __name__ == "__main__":
    asyncio.run(async_main())
