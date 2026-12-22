# voice-terminal 上游说明

- 上游仓库：<https://github.com/airem2024/voice-terminal>
- 我们最初整理时参考的提交：`96b1617`（主分支）。当时仓库没有 `LICENSE` 文件，所以本仓库不复制上游完整源码，只提供针对该提交的补丁（`patches/voice-terminal-dsh-216.patch`）和我们新增的 DSH 接入文件（`src/voice_terminal/`）。
- **当前许可状态**：作者 `airem2024` 在 2026-12-21 已明确同意本仓库保留这些补丁和适配文件（<https://github.com/airem2024/voice-terminal/issues/1>），并在上游提交 `5fb9cf71b0d562446c4297cee4f67dfd49bfd198`（"Add MIT License to the project"）中给 `voice-terminal` 补上了 **MIT License**（`Copyright (c) 2026 airem2024`）。GitHub API 的 `license` 字段当前为 `MIT`。
- 上游 MIT 许可证原文见 [`voice-terminal-LICENSE.txt`](voice-terminal-LICENSE.txt)。使用、修改或分发上游代码、本仓库补丁和适配文件时，请按 MIT 保留版权声明与许可声明。
- 本仓库根目录的 MIT License 覆盖我们自己的文档和新增代码；上游项目及其商标、文档、代码仍归原作者所有。
