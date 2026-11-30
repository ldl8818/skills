---
description: 主 Agent 按精确范围提交并普通 push，校验远端送达
argument-hint: "[可选：任务范围或文件]"
disable-model-invocation: true
---

# push

调用 `push` 或 `/push` 即授权主 Agent 直接提交并普通推送（不启子 Agent、不建 PR、不 force-push）。附加范围：$ARGUMENTS

1. 核对分支、HEAD、差异与暂存区，仅按指定或本次会话纯净改动范围同步受影响根文档并精确 `git add -- <path>`（禁用 `-A`/`.`，保留无关 WIP，严禁提交 `.env` 与密钥）。
2. 复用本会话已通过的相称验证，缺口处按需补跑；使用 `TZ=Asia/Shanghai git commit` 写中文提交说明（前缀 `init:`/`feat:`/`fix:`/`refactor:`/`docs:`/`chore:`，不加 `Co-Authored-By`）。
3. 普通 `git push` 到当前跟踪分支后，用 `git ls-remote` 核对远端 SHA 确认送达，简短汇报提交 SHA、范围与结果。
