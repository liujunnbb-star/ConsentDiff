# ConsentDiff GitHub Action

零依赖的 composite Action，使用既有的 ConsentDiff 引擎审计仓库里的两份相对路径 JSONL 轨迹。它离线、只读：不执行、不拦截、不重试任何工具，不运行轨迹文件中的代码，也不会把轨迹中的任意文本（ID、描述、工具名、参数键或值、错误消息）写入 workflow 命令或日志。

请固定版本标签或经过审阅的 commit，不要跟随移动分支：

```yaml
name: consent-audit
on: [pull_request]
permissions:
  contents: read
jobs:
  consent:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v4
      - uses: liujunnbb-star/ConsentDiff@v0.6.0
        with:
          before: traces/before.jsonl
          after: traces/after.jsonl
```

两个路径都相对于仓库工作区（`GITHUB_WORKSPACE`，Action 直接读取该变量，不接受覆盖）。路径可以包含空格与 Unicode，但必须是工作区内的普通文件（绝对路径、`..` 越界、软链接和目录都会以退出码 `2` 拒绝）。可选的 `html_out` 会写出自包含、无脚本、已脱敏的 HTML 报告；它必须是工作区相对路径或 `RUNNER_TEMP` 内的显式路径，且不得指向输入轨迹、`GITHUB_OUTPUT` 或 `GITHUB_STEP_SUMMARY`（同路径、软链接或硬链接）。留空（默认）则不写 HTML。

HTML 输出的父目录必须已经存在。例如，设置 `html_out: consentdiff-report.html` 会把结果写入工作区根目录。请为报告使用单独的文件名，已有普通文件会被替换。

[查看已通过的安装和 Action 检查](https://github.com/liujunnbb-star/ConsentDiff/actions/runs/52195671575) · [工作流源码](https://github.com/liujunnbb-star/ConsentDiff/blob/v0.6.0/.github/workflows/distribution.yml)

## 结果

| 退出码 | 含义 |
| --- | --- |
| `0` | 输入合法且没有回归：只含 `clean`、`fixed` 或 `persistent`。`persistent`（仍然失败，但没有新增违规类型、次数也未增加）不会让任务失败。 |
| `1` | 输入合法且至少有一例 `new` 或 `regressed`；该步骤失败。 |
| `2` | 输入或环境非法：文件缺失/不可读、JSONL 格式错误、schema 错误、重复 ID、未知事件、案例 ID 不一致、路径越界、目录或软链接、空输入；该步骤失败。 |

## 输出与摘要

只提供数值输出：`exit-code`、`regressions`（new + regressed）、`new`、`regressed`、`persistent`、`fixed`、`clean`、`total`，可在后续步骤使用：

```yaml
      - id: audit
        uses: liujunnbb-star/ConsentDiff@v0.6.0
        with:
          before: traces/before.jsonl
          after: traces/after.jsonl
      - if: always()
        run: echo "regressions=${{ steps.audit.outputs.regressions }} total=${{ steps.audit.outputs.total }}"
```

该步骤还会把上述数字的固定 Markdown 表格追加到 `GITHUB_STEP_SUMMARY`（可选；不设置该变量即关闭）。若写出了 `html_out`，摘要只追加一句固定说明“已写出 HTML 报告”，不回显路径。单行日志只打印固定文字与数字，例如 `ConsentDiff: exit=1 regressions=7 new=5 regressed=2 persistent=1 fixed=1 clean=1 total=10`。输入非法时 Action 写出 `exit-code=2` 与固定提示（如 `consentdiff-action: error: invalid trace input: ...`），绝不回显轨迹中的 ID、工具名、字段名或参数值——详细脱敏报告请在本地运行 `consentdiff diff`。若输出文件无法写入（`GITHUB_OUTPUT`、`GITHUB_STEP_SUMMARY` 或 HTML 报告），Action 以固定提示退出 `2`，不输出 traceback。

若希望保留红色结果但不让 workflow 失败，可加 `continue-on-error: true` 并显式断言 outcome 与 outputs（本仓库自己的 smoke 测试就是这样验证的）：

```yaml
      - id: audit
        uses: liujunnbb-star/ConsentDiff@v0.6.0
        continue-on-error: true
        with:
          before: traces/before.jsonl
          after: traces/after.jsonl
      - run: |
          test "${{ steps.audit.outcome }}" = "failure"
          test "${{ steps.audit.outputs.exit-code }}" = "1"
```

## 权限与安全

- 不需要任何密钥、令牌、网络或写权限；上面的 workflow 声明 `contents: read`，Action 本身不请求权限。
- Action 使用 Linux runner 自带的 Python 3（`python3 -I -B`），从 Action 根目录导入仓库自身的 `consentdiff` 包（标准库 `engine`、`schema`、`render`）；`action/` 下不再维护第二份副本，检出工作区中同名的 `consentdiff` 包也无法覆盖它。
- 输入通过环境变量传递，从不拼进 shell 命令；不会执行任何输入文件。
- 报告按设计脱敏：只计算案例 ID、工具名、参数键名、字段路径、违规类型和计数；Action 不向日志写入任何来自轨迹的文本。完整脱敏报告请在本地运行 `consentdiff diff`。

## 排障

- `GITHUB_WORKSPACE is not set to an existing directory`：请在 `actions/checkout` 之后的 job 中使用该 Action。
- `cd_before file was not found`：路径相对仓库根目录，请检查拼写，并确认文件已提交或在前一步生成。
- `cd_before must be a relative path` / `resolves outside the repository workspace` / `must be a regular file`：请提供检出目录内的普通文件，而不是绝对路径、软链接或目录。
- `invalid trace input`：某份 JSONL 缺失、格式错误、未通过 schema 校验，或两份轨迹的案例 ID 集合不一致（提示固定，不含任何轨迹文本）。在本地运行 `python3 -m consentdiff diff before.jsonl after.jsonl` 查看带 `file:line` 的详细报告。
- `refusing to run: ... conflicts with ...`：`html_out`、`GITHUB_OUTPUT` 或 `GITHUB_STEP_SUMMARY` 指向输入轨迹或彼此冲突（同路径、软链接或硬链接）；不会写入任何文件，退出 `2`。
- `could not write the GITHUB_OUTPUT file` / `could not write the GITHUB_STEP_SUMMARY file` / `could not write the HTML report`：目标无法写入；Action 以固定提示退出 `2`，不输出 traceback。
- 安装包不含该 Action 与 `skills/` 目录；请按上面的示例直接引用仓库标签。英文说明见 [actions.md](actions.md)。
