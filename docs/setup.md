# 签名和发布配置

## Developer ID 证书

使用有效 Apple Developer Program 会员的 **Developer ID Application** 证书。创建证书需要账号持有人权限，具体步骤见 [Apple 证书说明](https://developer.apple.com/help/account/certificates/create-developer-id-certificates)。

在生成 CSR 的 Mac 上安装下载的 `.cer`。打开钥匙串访问，在 **登录 → 我的证书** 中确认该证书关联了私钥，再导出为带强密码的 `.p12`。

将 `.p12` 编码到剪贴板，替换示例路径后执行：

```bash
base64 -i "/实际路径/macOS-DeveloperID-Signing.p12" | tr -d '\n' | pbcopy
```

该内容填写到 `APPLE_CERTIFICATE_P12_BASE64`，导出密码填写到 `APPLE_CERTIFICATE_PASSWORD`。

查看证书的 40 位 SHA-1 指纹：

```bash
security find-identity -v -p codesigning
```

找到 `Developer ID Application` 对应的指纹，填写到 `APPLE_SIGNING_IDENTITY`。在 Apple Developer 的 **Membership details** 中查看 10 位 Team ID，填写到 `APPLE_TEAM_ID`。

签名脚本会将临时钥匙串加入搜索列表，并导入仓库附带的 Apple Developer ID G2 中间证书，结束时恢复搜索列表。此文件是[Apple PKI](https://www.apple.com/certificateauthority/) 发布的公开证书，不包含私钥；其 DER SHA-256 为 `f16cd3c54c7f83cea4bf1a3e6a0819c8aaa8e4a1528fd144715f350643d2df3a`。

## 公证 API Key

进入 App Store Connect 的 **Users and Access → Integrations → App Store Connect API → Team Keys**。创建供公证使用的团队 Key，选择满足公证要求的最低角色，通常为 Developer。首次使用可能需账号持有人申请 API 访问权限。[Apple API Key 说明](https://developer.apple.com/help/app-store-connect/get-started/app-store-connect-api/)

| 配置 | 内容 |
| --- | --- |
| `APPLE_API_PRIVATE_KEY` | 下载的 `.p8` 全部原文，保留首尾标记和换行，不进行 Base64 编码 |
| `APPLE_API_KEY_ID` | Key ID |
| `APPLE_API_ISSUER_ID` | Issuer ID |

团队 API Key 的访问范围可能覆盖账号下多个应用。妥善保存只可下载一次的私钥，并按需轮换。

## GitHub Environment

进入本仓库 **Settings → Environments**，创建 `macos-signing`：

1. 添加 Required reviewers。
2. 若由同一维护者发起并批准发布，不勾选 Prevent self-review。
3. 关闭 Allow administrators to bypass configured protection rules。
4. Deployment branches and tags 选择指定分支，仅允许分支 `main`。
5. 按 [README 配置表](../README.md#配置)添加 3 个 Environment Secrets 和 4 个 Environment Variables。

环境应在首次运行前配置完成。YAML 不会自动创建审批规则；同名环境不存在时 GitHub 可能创建无保护的环境。

GitHub 发布使用本仓库的 `GITHUB_TOKEN`，无需创建 PAT 或额外的发布环境。仓库的 Actions 策略需允许官方 Actions 和发布 job 请求的 `contents: write`。默认 token 权限可以保持只读。

## 工具链

工作流使用标准 `macos-15` runner、Xcode 26.2、Python 3.12.10 和 Pillow 12.0.0。第三方 Actions 固定完整提交 SHA，Pillow wheel 固定 SHA-256。

runner 镜像会更新；若固定的 Xcode 被移除，应先审查并更新工作流。更新 Python 或 Pillow 时需同步核对 `requirements-build.txt` 中的 wheel 校验值。

## 排查失败

| 阶段 | 检查项 |
| --- | --- |
| 找不到工作流 | 工作流是否已推送到本仓库 `main` |
| 版本检查失败 | 上游版本格式、本仓库同名 Release、草稿或标签 |
| 等待审批 | `macos-signing` 的审批人、分支规则与运行页面 |
| 导入证书失败 | `.p12` 是否包含私钥、Base64 是否完整、导出密码是否正确 |
| P12 中找不到配置的证书 | 导出的证书是否与 `APPLE_SIGNING_IDENTITY` 对应 |
| 证书没有匹配的私钥 | 从钥匙串“我的证书”导出包含私钥的 `.p12`，更新 Base64 和导出密码 |
| 签名身份无效 | 证书有效期、撤销状态和 Developer ID 中间证书链 |
| 公证失败 | API Key 类型、Key ID、Issuer ID，以及日志中的 submission ID |
| 公证等待超时 | 查询已有 submission ID；超时仅结束本地等待，不代表 Apple 拒绝 |
| 发布失败 | Actions 写权限、同名草稿和版本标签规则 |

原始 Apple 诊断可使用同一凭证和 submission ID 调用 `xcrun notarytool log` 获取。不要将私钥或包含凭证的完整环境转储附在 Issue 中。

工作流提交后每分钟查询一次状态，App、DMG 各最多等待 60 分钟。运行 Summary 和 `notarization-<run_id>-<attempt>` artifact 保留提交 ID、最新状态及已生成的拒绝日志。

使用本机 `.p8` 查询状态：

```bash
xcrun notarytool info <submission-id> \
  --key /path/to/AuthKey.p8 --key-id <key-id> --issuer <issuer-id>
```

只有 App 和 DMG 均返回 `Accepted`、票据与 Gatekeeper 验证通过，才会发布 Release。失败运行不会保留签名中间包，不能仅凭旧提交 ID 恢复发布。需要重试时，从 `main` 发起新的工作流；对旧运行点击 Re-run 会继续使用旧版脚本。
