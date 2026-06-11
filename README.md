# 个人资产追踪与金融热点 SaaS

这是一个轻量级个人资产追踪项目，包含静态前端控制台、Python 自动化日报脚本，以及 GitHub Actions 定时调度。

## 文件说明

- `index.html`：以 `E:\AI\YieldBox\V0.0\index.html` 为基准的银河黑金前端控制台，包含本地隐私登录、基金持仓增删改、JSON 导出、热点解析、邮件模拟和部署说明面板。
- `main.py`：读取 `funds_config.json`，异步抓取天天基金估值，获取 Top 10 热点，调用大模型生成复盘，并通过 SMTP 发送黑金质感 HTML 邮件。
- `.github/workflows/daily_report.yml`：每天北京时间 17:30 自动运行日报脚本，也支持手动触发。
- `funds_config.example.json`：持仓配置模板。
- `.env.example`：本地环境变量模板。
- `requirements.txt`：Python 依赖。

## 数据库表结构建议（后续接入 Supabase 时使用）

当前基准前端使用 `localStorage` 保存登录邮箱与基金持仓，云同步按钮是模拟逻辑。后续如果要把它升级成真实 Supabase 云同步，可在 Supabase SQL Editor 执行：

```sql
create table if not exists public.fund_portfolios (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  user_email text not null,
  funds jsonb not null default '[]'::jsonb,
  updated_at timestamptz not null default now(),
  unique (user_id)
);

create table if not exists public.daily_reports (
  id uuid primary key default gen_random_uuid(),
  user_id uuid references auth.users(id) on delete cascade,
  user_email text not null,
  report_date date not null default current_date,
  asset_snapshot jsonb not null default '{}'::jsonb,
  hot_topics jsonb not null default '[]'::jsonb,
  ai_summary text not null default '',
  created_at timestamptz not null default now()
);

alter table public.fund_portfolios enable row level security;
alter table public.daily_reports enable row level security;

create policy "Users can read own portfolio"
on public.fund_portfolios for select
to authenticated
using (auth.uid() = user_id);

create policy "Users can insert own portfolio"
on public.fund_portfolios for insert
to authenticated
with check (auth.uid() = user_id);

create policy "Users can update own portfolio"
on public.fund_portfolios for update
to authenticated
using (auth.uid() = user_id)
with check (auth.uid() = user_id);

create policy "Users can read own reports"
on public.daily_reports for select
to authenticated
using (auth.uid() = user_id);

create policy "Users can insert own reports"
on public.daily_reports for insert
to authenticated
with check (auth.uid() = user_id);
```

## 前端部署步骤

1. 将 `index.html` 推送到 GitHub 仓库根目录。
2. 进入仓库 `Settings -> Pages`。
3. `Build and deployment` 选择 `Deploy from a branch`。
4. 分支选择 `main`，目录选择 `/root`，保存。
5. GitHub Pages 发布完成后，打开页面，输入邮箱和密码进入控制台。
6. 在“持仓配置管理”里维护基金，点击“导出持仓配置 (JSON)”生成 `funds_config.json`。

## 本地运行后端

Windows PowerShell：

```powershell
Copy-Item funds_config.example.json funds_config.json
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py --config funds_config.json
```

macOS / Linux：

```bash
cp funds_config.example.json funds_config.json
cp .env.example .env
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py --config funds_config.json
```

运行后会生成：

- `daily_report_preview.html`：日报邮件预览。
- `daily_report_data.json`：本次抓取和总结数据。

## AI 总结配置

不配置 `AI_API_KEY` 时，脚本会使用本地规则生成摘要。

DeepSeek 示例：

```env
AI_API_KEY=sk-你的key
AI_API_BASE=https://api.deepseek.com/v1
AI_MODEL=deepseek-chat
```

OpenAI 示例：

```env
AI_API_KEY=sk-你的key
AI_API_BASE=https://api.openai.com/v1
AI_MODEL=gpt-4o-mini
```

## 热点接口配置

`HOT_TOPICS_ENDPOINT` 可填第三方财经热榜 JSON 接口。脚本兼容以下返回形式：

```json
[
  { "name": "AI 算力", "heat": 98 },
  { "name": "半导体", "heat": 94 }
]
```

或：

```json
{
  "data": [
    { "title": "AI 算力", "score": 98 }
  ]
}
```

如果未配置或接口失败，脚本会使用内置模拟 Top 10。

## SMTP 邮件配置

常见邮箱需要使用“授权码”，不是网页登录密码。

QQ 邮箱示例：

```env
SMTP_HOST=smtp.qq.com
SMTP_PORT=465
SMTP_USER=你的QQ邮箱@qq.com
SMTP_PASSWORD=邮箱授权码
SMTP_FROM=你的QQ邮箱@qq.com
EMAIL_TO=收件邮箱@example.com
```

163 邮箱示例：

```env
SMTP_HOST=smtp.163.com
SMTP_PORT=465
SMTP_USER=你的邮箱@163.com
SMTP_PASSWORD=邮箱授权码
SMTP_FROM=你的邮箱@163.com
EMAIL_TO=收件邮箱@example.com
```

## GitHub Actions 自动日报

1. 将项目推送到 GitHub 仓库。
2. 进入仓库 `Settings -> Secrets and variables -> Actions -> New repository secret`。
3. 新增以下 Secrets：

```text
FUNDS_CONFIG_JSON      前端导出的 funds_config.json 完整数组内容
AI_API_KEY             可选
AI_API_BASE            可选，例如 https://api.deepseek.com/v1
AI_MODEL               可选，例如 deepseek-chat
HOT_TOPICS_ENDPOINT    可选
SMTP_HOST              必填
SMTP_PORT              必填，通常 465
SMTP_USER              必填
SMTP_PASSWORD          必填，邮箱授权码
SMTP_FROM              必填
EMAIL_TO               必填
```

4. 打开 `Actions -> Daily Asset And Hot Topics Report -> Run workflow` 手动测试一次。
5. 测试成功后，调度会在每天北京时间 17:30 自动执行。

## 持仓配置格式

基准前端导出的格式是数组：

```json
[
  {
    "code": "015643",
    "name": "招商中证同业存单AAA",
    "amount": 10
  },
  {
    "code": "008888",
    "name": "华夏国证半导体芯片C",
    "amount": 1
  }
]
```

`main.py` 也兼容 `{ "user_email": "...", "funds": [...] }` 这种对象格式，但推荐直接使用前端导出的数组。

`amount` 表示买入持仓本金。脚本根据公开估算涨跌幅计算当日估算盈亏：

```text
当日盈亏 = amount * 今日估算涨跌幅 / 100
估算资产 = amount + 当日盈亏
```

## 注意事项

- 天天基金估值接口属于公开网页接口，可能存在延迟、限流或字段变化。
- GitHub Actions 免费仓库的定时任务可能有几分钟延迟。
- 日报和热点内容仅用于个人信息整理，不构成投资建议。
