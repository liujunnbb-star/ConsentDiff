# ConsentDiff 安装说明

ConsentDiff 是一个离线、零依赖的命令行工具，依据显式的一次性授权审计 Agent 动作轨迹，并附带 `consentbench` 合成基准。需要 Python 3.8 或更高版本；核心没有运行时依赖（可选 `langgraph` extra 仅用于 LangGraph 演示）。

## 离线安装

在联网环境下载 [Python wheel](https://github.com/liujunnbb-star/ConsentDiff/releases/download/v0.6.0/consentdiff-0.6.0-py3-none-any.whl) 和 [SHA256SUMS](https://github.com/liujunnbb-star/ConsentDiff/releases/download/v0.6.0/SHA256SUMS)。核对文件摘要后，将 wheel 放在目标环境的当前目录中，在已激活的虚拟环境下运行以下命令。

```sh
python3 -m pip install --no-index --no-deps ./consentdiff-0.6.0-py3-none-any.whl
consentdiff demo
consentbench recompute
python3 -m consentbench.compare_runs --check
```

## 从源码安装

从发布标签的源码归档安装（有更新版本时替换标签）：

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install https://github.com/liujunnbb-star/ConsentDiff/archive/refs/tags/v0.6.0.zip
consentdiff demo
consentbench validate
```

或者在源码检出目录中零安装运行：

```sh
git clone https://github.com/liujunnbb-star/ConsentDiff.git
cd ConsentDiff
python3 -m consentdiff demo
python3 -m consentdiff diff examples/before.jsonl examples/after.jsonl
```

安装包提供两个控制台命令 `consentdiff` 与 `consentbench`、自带的合成演示轨迹，以及完整的离线基准数据、提示、归档原始预测、结果与两次运行的对比报告。仅源码仓库提供的内容——LangGraph 演示、静态工作台、GitHub Action 源码、智能体 Skill、测试与工作流——不包含在安装包中。

退出码：`0` 无回归（`clean`、`fixed` 或 `persistent`），`1` 至少一例 `new` 或 `regressed`，`2` 输入或输出路径非法。报告不打印原始参数值。

许可：MIT（见仓库根目录 `LICENSE`）。
