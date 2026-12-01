# Naiwa Pointer Release

[Naiwa Pointer](https://github.com/cfngc4594/naiwa-pointer) 的 macOS 构建、Developer ID 签名、公证和 DMG 发布工具。

支持 Apple Silicon（arm64）和 macOS 14+。产物发布到 [fly6516/naiwa-pointer-release Releases](https://github.com/fly6516/naiwa-pointer-release/releases)。

## 工作流程

```text
获取上游源码 → 编译 → 人工批准 → 签名和公证
→ 制作并验证 DMG → 发布到本仓库 Releases
```

构建、签名和发布分别运行。Apple 凭证仅用于签名步骤；GitHub 发布使用自动提供的 `GITHUB_TOKEN`，不需要 PAT。

## 配置

需要有效的 Apple Developer Program 会员资格，以及 Developer ID Application 证书和公证凭证。

在本仓库创建受审批保护的 `macos-signing` Environment，配置以下项目：

| 类型 | 名称 | 内容 |
| --- | --- | --- |
| Secret | `APPLE_CERTIFICATE_P12_BASE64` | 包含私钥的加密 `.p12` 文件，单行 Base64 |
| Secret | `APPLE_CERTIFICATE_PASSWORD` | `.p12` 导出密码 |
| Secret | `APPLE_API_PRIVATE_KEY` | 公证团队 API Key 的 `.p8` 完整原文 |
| Variable | `APPLE_TEAM_ID` | Apple Developer Team ID |
| Variable | `APPLE_SIGNING_IDENTITY` | Developer ID Application 证书的 SHA-1 指纹 |
| Variable | `APPLE_API_KEY_ID` | 公证 API Key ID |
| Variable | `APPLE_API_ISSUER_ID` | 公证 API Issuer ID |

环境仅允许 `main`，配置 Required reviewers，关闭管理员绕过规则。由同一维护者发起和批准发布时，允许 self-review。

证书导出、凭证获取和环境设置见[配置说明](docs/setup.md)。

## 简化模式

将工作流和脚本推送到本仓库 `main`，等待 **Check release tooling** 通过。

1. 进入 **Actions → Quick release latest main → Run workflow**。
2. Branch 选择 `main`，点击运行，无需填写 SHA 或版本。
3. 构建完成后，核对 Summary 中的源码提交和版本。
4. 点击 **Review deployments**，批准 `macos-signing`。
5. 签名、公证和验证通过后，在本仓库 Releases 下载安装包。

也可使用 GitHub CLI：

```bash
gh workflow run quick-release.yml --repo fly6516/naiwa-pointer-release --ref main
```

简化模式在运行开始时固定上游 `main` 的完整 SHA，从该提交的 `scripts/build_app.sh` 读取 `CFBundleShortVersionString`。不自动递增版本；本仓库已存在同名 Release、草稿或标签时会停止。

简化模式执行真实签名、公证和公开发布。目前仅向本仓库发布；`upstream/` 中的同步模板未启用。

## 手动模式

进入 **Actions → Build and release macOS DMG → Run workflow**：

| 输入 | 说明 |
| --- | --- |
| `source_sha` | 上游 `main` 历史中的完整 40 位小写提交 SHA |
| `version` | 三段数字版本，例如 `1.0.0`，不加 `v` |
| `sign_and_publish` | 关闭时仅构建；开启时经批准后签名、公证并发布 |

仅构建模式上传未签名应用压缩包，不生成正式 DMG 或 Release。版本格式变化、指定旧提交或需要自定义版本时可使用手动模式。

## 发布产物与验证

| 文件 | 用途 |
| --- | --- |
| `NaiwaPointer-<version>-arm64.dmg` | 已签名、公证并附加票据的安装包 |
| `SHA256SUMS.txt` | DMG 的 SHA-256 |
| `release.json` | 源码提交、版本、签名身份和公证记录 |

下载三个附件后，在下载目录执行：

```bash
shasum -a 256 -c SHA256SUMS.txt
```

自动检查覆盖签名身份、Hardened Runtime、公证票据、Gatekeeper 和 DMG 内应用。发布后还需在真实 Mac 上验证启动、光标替换、配色、动画和退出恢复。

签名或公证失败时不会发布替代包。上传失败可能留下草稿；检查失败步骤和草稿后重试，工作流不会覆盖已有版本。Actions 临时产物保留三天，公开 Release 附件持续保留。

App 和 DMG 分别提交公证，每次最多等待 60 分钟，每分钟输出状态。提交 ID 写入运行 Summary；公证回执及拒绝日志作为独立 Actions artifact 保留七天，不包含私钥。等待超时不会取消 Apple 端处理。

## 本地检查

```bash
for script in scripts/*.sh; do bash -n "$script"; done
python3 -m unittest discover -s tests -v
shellcheck scripts/*.sh
actionlint .github/workflows/*.yml upstream/.github/workflows/*.yml
npx --yes markdownlint-cli2@0.24.2
git diff --check
```

单元测试不需要 Apple 凭证，不能代替真实签名和公证验证。开发环境与提交要求见 [CONTRIBUTING.md](CONTRIBUTING.md)，安全问题报告见 [SECURITY.md](SECURITY.md)。

## 许可证

发布工具采用 [MIT License](LICENSE)。上游应用源码、名称、图标和光标素材的授权以其权利人提供的许可为准。
