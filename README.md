# Refactor-RSI

**让自动重构从执行轨迹中学习。** Refactor-RSI 将同一重构任务的两次执行放在一起比较，找出原策略遗漏的检查或不合理的操作顺序，再为同一语言、同一代码异味的其他项目生成可复用的重构指导。

框架与 [Opencode-Refactoing](https://github.com/Edisonwudi/Opencode-Refactoing) 配合使用。上游运行器负责修改代码、检测异味和执行构建测试。RSI 负责改进交给重构智能体的**专项检查清单、操作步骤和失败恢复建议**。

[核心思路](#核心思路) · [技术架构](#技术架构) · [快速开始](#快速开始) · [多语言工作流](#多语言工作流)

## 核心思路

一次重构未通过验收，可能是修改后仍有异味，也可能是构建失败，或在验证前就用完了时间。仅凭最终状态，很难判断下一次应该先做什么。RSI 将工具调用的先后顺序与验收信息结合起来，分三步修订策略。

1. **对照执行轨迹。** 在同一调优任务上，A 使用原始流程，B 使用上一版策略。框架按时间排列读取、搜索、编辑和验证等事件，并补充源码变更、异味复查及构建测试状态。提案模型接收轨迹摘要，不接收原始源码、工具参数或完整会话。
2. **从观察生成新策略。** 模型分别记录两条轨迹中的事实（`experience`），定位原策略的潜在不足（`weakness`），说明修订理由（`revision`）。它可以增删、合并或重排检查项（`checklist`），编排重构步骤（`steps`），并给出遇到阻碍时的处理办法（`recovery`）。
3. **用相同标准验证。** 框架校验并冻结候选策略，将清单、步骤和恢复建议追加到原任务指令。原运行器仍按相同的检测规则、时间预算和构建测试要求验收。下一轮只读取调优任务的轨迹，测试任务用于独立评估。

例如，若轨迹显示智能体反复搜索、迟迟没有开始验证，模型可以把“检查所有相关代码”改写为“先圈定受影响的调用点，完成一次保持行为的小范围修改后立即验证，再根据诊断决定是否扩大修改范围”。下一轮会检验这项调整是否有效。

## 技术架构

```mermaid
flowchart TD
    A["原流程轨迹"] --> T["提取事件时序与验收信号"]
    B["上一版策略轨迹"] --> T
    T --> R["模型对照轨迹，定位不足"]
    P["原检查清单与重构步骤"] --> R
    R --> C["修订清单、步骤与恢复建议"]
    C --> V{"提案校验"}
    V -->|退回修改| R
    V -->|通过| F["冻结候选策略"]
    F --> Y["B · 原任务追加新指导"]
    X["A · 原始任务"] --> E["隔离执行与统一验收"]
    Y --> E
    E --> S["复核任务、变更与验收凭证"]
    S -->|仅调优轨迹| T
    S -->|测试轨迹| O["独立评估"]
    F -.->|下一轮| P
    classDef revise fill:#e1f4ed,stroke:#20836e,color:#123f35
    classDef check fill:#e5efff,stroke:#3769b4,color:#183867
    class R,C,F revise
    class T,E,S check
```

| 模块 | 代码入口 | 职责 |
| --- | --- | --- |
| 轨迹提取 | [extract_v2.py](paired/extract_v2.py) | 核对训练任务与验收记录，提取相对时间、工具类型和完成状态 |
| 策略修订 | [evolve.py](paired/evolve.py) · [coding_plan.py](coding_plan.py) | 组织模型输入，检查提案字段、重复项、禁用内容及新旧策略差异 |
| 任务组装 | [policy.py](paired/policy.py) | 按语言和异味匹配策略，将指导文本追加到 `_task_prompt`，保留原验收命令 |
| 配对执行 | [trial_v2.py](paired/trial_v2.py) · [run.py](paired/run.py) | 校验冻结版本，在独立容器中分别执行原任务与候选任务 |
| 复核与迭代 | [verify_v2.py](paired/verify_v2.py) · [experiment_v2.py](paired/experiment_v2.py) | 核对两侧任务差异、正式验收凭证和策略来源，衔接下一轮 |

## 快速开始

先用 **Python 3.11** 运行离线示例，了解策略如何改变候选重构操作的搜索顺序。该入口只处理 Python 嵌套代码，无需模型密钥、WSL 或 Docker。完整的多语言工作流见下一节。

在 Windows PowerShell 中克隆仓库，安装依赖并下载与运行器匹配的[上游源码快照](https://github.com/Edisonwudi/Opencode-Refactoing/tree/fd2314e917aed945d1ea33360585bb2f78a13ee3)。

```powershell
git clone https://github.com/Edisonwudi/Refactor-RSI.git
Set-Location Refactor-RSI
$env:PYTHONUTF8 = "1"
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements.txt

$rev = "fd2314e917aed945d1ea33360585bb2f78a13ee3"
$zip = "..\Opencode-Refactoing-$rev.zip"
Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/Edisonwudi/Opencode-Refactoing/archive/$rev.zip" -OutFile $zip
Expand-Archive -LiteralPath $zip -DestinationPath ..\refactor-source
$src = "..\refactor-source\Opencode-Refactoing-$rev"
& $py experiment.py $src --offline --out ..\rsi-offline
```

在输出目录中，`proposals.json` 保存候选策略，`frozen.json` 保存选定的操作顺序，`baseline.diff` 和 `rsi.diff` 可用于比较代码变更。重跑时请给 `--out` 指定新目录。

## 多语言工作流

[paired/](paired/) 中的运行器覆盖 C、C++、Java 和 Python。以下命令沿用上一步的 PowerShell 会话。公开仓库提供源码，任务计划、执行轨迹和策略文件由本地运行生成。

### 1. 准备运行环境

- Windows 侧安装 OpenCode CLI，确保 `opencode` 可在终端调用。在线步骤会提示输入 Coding Plan 密钥，请勿将密钥写入源码或命令行。
- WSL 侧需要 Python 3、Docker、可访问 Windows 工作目录的挂载点，以及对 `/root` 下工作区的写权限。启动脚本默认使用 `mini-refactor-fresh` 发行版。若名称不同，请同步调整 [launch.py](paired/launch.py)、[tune.py](paired/tune.py) 和 [experiment_v2.py](paired/experiment_v2.py)。
- 在 WSL 的 Docker 环境中预先准备上游验收镜像 `edisonwd/autorefactor-<语言>:acceptance-v1`，语言标识为 `c`、`cpp`、`java` 和 `python`。镜像须包含原运行器所需的项目环境和启动脚本。

### 2. 建立初始策略与配对轨迹

首次运行时请确认 WSL 中的 `/root/rsi-low9-v1` 尚不存在。[prepare.py](paired/prepare.py) 会新建该工作区，核对原始 ZIP 的提交标识和文件摘要，生成 `paired/plan.json`。请保留下载的 ZIP，不要重新压缩。后续脚本在导入时会读取任务计划。

```powershell
$distro = "mini-refactor-fresh"
$env:WSL_UTF8 = "1"
$archive = wsl -d $distro --exec wslpath -a -u (Resolve-Path $zip).Path
wsl -d $distro --exec python3 paired/prepare.py $archive
& $py paired/launch.py train A 1
& $py paired/tune.py --workers 1 --test
& $py paired/report.py
```

`launch.py` 先采集原流程的调优轨迹。`tune.py` 建立初始策略并执行配对任务。`report.py` 生成后续测试报告需要的本地基线文件。已有完整初始工作区时可直接进入下一步。

### 3. 生成、检查和迭代策略

```powershell
& $py paired/experiment_v2.py round01 --phase freeze
```

打开 `paired/round01/proposals/` 查看模型的观察、修订理由和新策略。确认内容后，用同一个轮次名运行调优或独立测试。

```powershell
& $py paired/experiment_v2.py round01 --phase train --workers 1
& $py paired/experiment_v2.py round01 --phase test --workers 1
```

完成父轮的 `train` 阶段后，指定 `--parent` 即可让模型读取该轮策略与调优轨迹，生成下一版候选。

```powershell
& $py paired/experiment_v2.py round02 --parent round01 --phase freeze
```

同名轮次复用已冻结的提案和已完成的任务。需要重新生成策略时请换用新轮次名，并保留父轮工作区以供核验。请勿将执行轨迹、运行凭证和报告提交到公开仓库。
