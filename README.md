# 投资纪律执行助手

项目面向个人长期投资，目标是交付 Android 10+ 签名 APK，支持基金研究、投资监控和纪律监督。当前仓库提供可运行的 Python 原型和需求基线。Android 应用、实际持仓覆盖和真实 AI 联调仍在验证阶段。

## 本地安装

需要 Git、Python 3.11.5 或以上及 [uv](https://docs.astral.sh/uv/getting-started/installation/)。项目使用 `pyproject.toml` 声明依赖，使用 `uv.lock` 固定解析结果。安装及启动命令均在仓库根目录执行。

```sh
uv sync --locked
```

需要 GitHub 仓库地址时，从 GitHub 复制克隆链接。若通过 Git bundle 迁移，在下载文件所在目录执行 `git clone -b chore/codex-cli-migration ./investment-discipline-assistant.bundle investment-discipline-assistant`，然后进入目录。使用 Codex CLI 时，在此目录运行 `codex`。项目约定见 [AGENTS.md](./AGENTS.md)。

## 配置与启动

行情接口仅监听 `127.0.0.1`，默认端口为 `8765`。行情数据来自 AKShare 的公开接口。在线查询需要网络，当前原型无需服务账号或 API 密钥。

```sh
uv run --locked python poc/market_data.py --port 8765
```

在另一个终端查询公开样本。Windows PowerShell 若有别名冲突，可使用 `curl.exe`。

```sh
curl 'http://127.0.0.1:8765/v1/observation?market=sse&code=513500&kind=unit_nav'
```

`market` 支持 `sse`、`szse` 和 `cn_fund`。上市 ETF 支持 `close`，基金净值使用 `unit_nav`。接口返回数据来源、估值日期、获取时间、币种和数值。非法参数返回 HTTP 400，暂时无可用来源返回 HTTP 503。

如需自定义本机端口，可复制 [.env.example](./.env.example) 到 `.env`。POSIX Shell 可以按以下方式加载模板。程序通过 `--port` 接收端口值。

```sh
test -f .env || cp .env.example .env
set -a
. ./.env
set +a
uv run --locked python poc/market_data.py --port "${MARKET_PORT:-8765}"
```

## 数据库初始化

当前原型为无状态服务，持久化数据库及迁移脚本在 Android 集成后确定。初始化入口只检查当前 Python 的 SQLite 能力，可以反复运行。

```sh
uv run --locked python scripts/init_db.py
```

## 测试

```sh
uv run --locked python -m unittest discover -s poc -v
```

单元测试使用合成样本和模拟行情提供方，可离线运行。启动后的公开行情查询是独立的联网验证，结果受上游可用性影响。

## 文件与交接

- `poc/investment_rules.py` 包含数据新鲜度、基金溢折价、组合回撤、定投进度、策略重审和 AI 请求边界的参考实现。
- `poc/market_data.py` 提供最小只读 HTTP 接口，并在 ETF 主数据源失败时尝试替代源。
- `poc/test_*.py` 包含原型验收用例。
- [V1.1 开发基线](./投资纪律执行助手_需求书_V1.1_开发基线.md) 和 [技术验证记录](./投资纪律执行助手_V1.1_技术验证记录.md) 说明功能范围、验收条件与构建证据。
- [PROJECT_STATUS.md](./PROJECT_STATUS.md) 记录交接状态和本轮测试。[NEXT_STEPS.md](./NEXT_STEPS.md) 给出后续任务顺序。

历史文档的聊天分享及私有 Page 链接在仓库副本中已脱敏。历史报告所列的 V1.0 原件校验值对应原工作区，仓库脱敏副本的文件校验值会有差异。
