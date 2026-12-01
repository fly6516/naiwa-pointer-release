# Contributing

感谢帮助改进 Naiwa Pointer 的发布工具。这个仓库负责构建、签名、公证和发布流程；应用本身的功能由[源码项目](https://github.com/cfngc4594/naiwa-pointer)维护。

## 提交修改

1. 从当前 `main` 创建分支，保持修改集中在一个问题或功能上。
2. 修改行为时同步更新 README 或 `docs/` 中对应的操作说明。
3. 运行下面的本地检查，在 PR 中说明问题、改动行为和验证结果。
4. 涉及工作流、签名脚本、权限或发布目标时，请明确说明访问范围和失败处理。

```bash
for script in scripts/*.sh; do bash -n "$script"; done
python3 -m unittest discover -s tests -v
shellcheck scripts/*.sh
actionlint .github/workflows/*.yml upstream/.github/workflows/*.yml
npx --yes markdownlint-cli2@0.24.2
git diff --check
```

单元测试和格式检查不需要 Apple 凭证。ShellCheck、actionlint 和 Node.js 22+ 需要预先安装；CI 会执行同类检查。macOS 构建测试需要 Xcode 和 Pillow，固定版本见工作流与 `requirements-build.txt`。

## 文档和代码格式

- 使用 UTF-8、LF 换行和文件末尾换行，遵循 `.editorconfig`。
- Markdown 标题逐级递进，代码块注明语言，链接使用描述性文字，表格保持一致格式。
- 文档使用相对路径连接仓库内文件；命令中的路径示例需明确标为占位符。
- 不把本地绝对路径、日志截图里的凭证或账号敏感信息提交到仓库。

## 凭证与发布边界

- 不提交证书、私钥、密码、真实 token、环境变量转储或签名 Keychain。
- PR 检查不访问 Apple 签名凭证。真实签名仅由维护者在 `macos-signing` 环境批准后执行。
- 发布目标限定为运行工作流的本仓库。
- `upstream/` 是未启用的同步模板；不要因修改模板而自动部署到源码仓库。
- 不使用真实 Apple 凭证编写单元测试；使用替身工具验证失败边界和清理逻辑。

## 许可证

本仓库发布工具采用 [MIT License](LICENSE)。贡献的代码应具有可分发的授权；上游应用源码、名称、图标和光标素材的授权不因本仓库许可证而改变。
