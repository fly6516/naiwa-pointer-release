# Security Policy

## 支持范围

安全修复优先应用于本仓库当前 `main`。使用旧版本发布工具的维护者应检查更新，并在使用前审查工作流和脚本。

## 报告安全问题

请通过仓库的 [Private vulnerability reporting](https://github.com/fly6516/naiwa-pointer-release/security/advisories/new) 入口报告。若该功能未启用，可以先提交不含漏洞细节的 Issue，请维护者提供私下沟通方式。

报告应包含受影响的脚本或工作流、复现条件、预期影响和已做的验证。不要公开私钥、证书密码、真实 token、可利用的详细步骤或包含凭证的日志。

## 凭证泄露

如果发现凭证已经泄露，应立即联系账号持有人，撤销或更换受影响的凭证，检查工作流修改和已发布产物，并更新 GitHub Environment Secrets。删除 Git 提交、文件或日志不能让已经泄露的凭证恢复安全。

Developer ID 证书、公证 API Key 和 GitHub token 是不同凭证，需分别处理。Developer ID 撤销可能影响已有签名应用的安装和运行，处理前应核对影响范围并遵循 Apple 的流程。

## 安全设计

- Apple 凭证存放在受审批保护的 `macos-signing` 环境，仅在签名步骤注入。
- 编译与签名使用不同的临时 runner，签名步骤不执行上游脚本或下载的应用。
- 发布只使用本仓库自动提供的 `GITHUB_TOKEN`，不需要 PAT 或跨仓库写权限。
- 产物传递验证 artifact ID、文件摘要、压缩包路径和应用元数据。
- 只有签名、公证、票据附加和验证全部成功的产物才能进入 Release。
- 本地 Secret 值以及导出的 `.p12`、`.p8` 不应进入 PR、Issue 或聊天。

GitHub Secret 掩码和 `.gitignore` 都不能替代工作流审查与访问控制。批准发布表示维护者认可该源码和产物，不代表自动化已经证明代码安全。
