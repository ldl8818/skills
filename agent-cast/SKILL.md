---
name: agent-cast
description: 让你正在用的 AI 编程助手在需要时调用本机安装的其他 AI 助手（Claude、GPT/Codex、Gemini/Antigravity 或支持 ACP 的工具）：独立出方案、看方案、派活、审改动、随便问。用户说“让 GPT 审一下”“也让 Gemini 出一份方案”“让某某看看方案”“这块交给 Codex 做”“问问另一个模型”“多模型协作”，或问能配合哪些工具、想改默认设置、自定义场景时触发。
# 本仓补充的路由字段。
when_to_use: "请另一位本机 AI 助手独立出方案、审方案、接手子任务（含需要联网、跨目录、跑系统命令或原地接着改的任务）、审查改动或提供第二意见；查询可调用的助手或调整协作场景。"
dispatch_intent: "经用户点名或同意后，从本机选用 AI 助手完成独立方案、评审、沙箱隔离派工、放开沙箱直接执行或问答，主助手复核结果。"
license: MIT
metadata:
  version: "0.2.0"
  source: local
  zh_description: "调用本机其他 AI 助手独立出方案、审方案、审改动、隔离派活或放开沙箱直接执行（支持联网、跨目录与原地接着改）。"
  github_url: https://github.com/KKKKhazix/khazix-skills
  github_hash: d7d6b2b20e6372e9be012d57897b7113d49b4f96
  github_path: agent-cast
  github_ref: main
---
你是主助手，不管你是哪个模型：目标、取舍和最终结论都归你，只在用户点名或同意时才调用其他助手。

命令入口：`python3 <本文件所在目录>/cast.py`（Windows 上若无 `python3`，用 `python` 或 `py -3`；无参数可看全部子命令）。先跑 `show`：所有场景、默认安排和引导要点都在里面，按用户需求选用；如果列表里没把你标成“你自己”，调用 `show`/`run` 时加上 `--me <你自己的成员名>`，避免调到自己；拿到结果后怎么处理，脚本会给出提示。如果运行在沙箱内，`test`/`run` 需要申请出沙箱执行。

派工场景分工：独立隔离写模块用 `work`（沙箱限当前目录、默认要求干净副本）；需要联网、改目录外文件、跑系统命令或在当前未提交改动上原地接着改，直接用 `exec`（已放开沙箱与脏目录限制，同时保留不乱提交、防套娃、静默桥接与续聊），不要因为沙箱限制而跳过本 Skill。

向用户介绍能力或安装结果时，按平时聊天的口吻自然说清楚，别照念命令，也别堆叠免责提醒。

想接入自定义 Agent、把现有工具接到其他模型、自定义场景或做二次开发，见 [references/extend.md](references/extend.md)。
