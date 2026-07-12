# GroundedSeek

GroundedSeek 是一个本地优先、搜索源可替换、答案可追溯的联网研究助手。

当前处于阶段 0：跨平台工程骨架与运行基线。项目的长期范围、架构、阶段门禁和验收标准见 [`GroundedSeek_完整开发实施方案.md`](./docs/GroundedSeek_完整开发实施方案.md)，当前可执行任务见 [`docs/current-phase.md`](./docs/current-phase.md)。

## 当前能力

- FastAPI `/health` 最小服务；
- Python 3.12 工程与测试骨架；
- Windows、Ubuntu、Debian 的安装入口；
- Windows/Linux CI；
- 本地 SearXNG 开发配置。

搜索、网页读取、证据检索和回答生成尚未实现，不应把当前仓库描述为可用搜索产品。

## 快速开始

Windows PowerShell：

```powershell
.\scripts\windows\bootstrap.ps1
.\backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Ubuntu / Debian：

```bash
./scripts/linux/bootstrap.sh
./backend/.venv/bin/python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

验证：

```text
http://127.0.0.1:8000/health
```

## 开发约束

开始修改前请阅读 [`AGENTS.md`](./AGENTS.md)。本项目默认不使用商业搜索 API，也不会自动下载模型。
