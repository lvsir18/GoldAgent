# 从问答对照扩展到黄金研究任务评测（2026-11-16）

## 为什么不能只增加题量

11月9日8题真实MiMo试测的固定规则成绩为普通LLM 5/8、通用Agent 4/8、GoldAgent 4/8，尚无整体优势证据。这些是反复使用的开发题，不能用新题替换失败题后宣布进步。另有已确认的标签、括号及否定措辞提取局限；本轮不改旧评分器、不重算旧分数。后续修正提取器须补跨组反例，再统一重算全部冻结回答，不能只“修绿”GoldAgent。

现有同证据实验提前把工具资料交给三组，主要检验获得资料后的回答能力。若把“自主取得信息”也混进该成绩，会漏测Agent的取证价值；若只让GoldAgent有工具，又不能证明其优于通用Agent。应同时保留两种条件，并控制模型、题目、工具、预算、资料版本和评分规则。

## GitHub调研及借鉴范围

本轮读取了下列原项目README，版本指纹记录在[来源清单](../evals/datasets/gold_research_v2.sources.json)。只借鉴方法，本仓库新增题目均为原创合成任务；未复制上游题目、答案、PDF、模型权重或代码，也没有运行这些项目的官方榜单。

| 项目 | 可借鉴之处 | 与GoldAgent的区别 |
|---|---|---|
| [FinQA](https://github.com/czyssrs/FinQA) | 表格与文本中的金融数值推理，程序执行结果验证；项目也记录过检索格式引入标签泄漏的修复 | 企业财报问答，不直接等于黄金研究工作流 |
| [ConvFinQA](https://github.com/czyssrs/ConvFinQA) | 连续追问中的数值依赖，不能只考单轮独立题 | 不直接检验GoldAgent的行情工具和真实会话API |
| [FinanceBench](https://github.com/patronus-ai/financebench) | 对照完整文档检索与已提供证据，结合证据页和人工审核 | README公开样本为150题，不能把其完整10231题都说成已公开或已接入 |
| [FinSearchComp](https://github.com/randomtutu/FinSearchComp) | 时效数据获取、历史查找、多来源调查；区分完整发布和AkShare兼容版本 | 实时答案与数据可用性会变化，不能直接套用为固定黄金真值 |
| [τ-bench系列](https://github.com/sierra-research/tau2-bench) | 固定环境、工具交互、多轮任务及整段成功；冻结版本后比较 | 原项目领域、状态变更与模拟用户不等于本项目的只读黄金研究能力 |

旧[τ-bench仓库](https://github.com/sierra-research/tau-bench)已提示任务过时并引导至后续仓库，本轮没有安装它的旧任务。FinanceBench根目录未找到LICENSE文件，本轮也没有引入其数据。FinQA与FinSearchComp分别可在其仓库查看MIT、CC-BY-4.0许可证；后续若导入原始样本，应另行核对目标文件、许可和引用要求，不把网页可读取当作已完成授权核查。

## 已落地的评测设计

新增[gold_research_v2.jsonl](../evals/datasets/gold_research_v2.jsonl)，共50个任务实例、12个题族：

- 开发部分34个实例、8个题族：表格增长率、加权成本、单位换算、行情到持仓估值、时效新闻、宏观数据缺失、收益路径审查、持仓多轮更正。
- 留出候选16个实例、4个题族：规则版本、模型共同样本、缺信息澄清、文档注入。按题族隔离，不让同族跨开发/留出划分。
- 多轮部分是两段三轮任务。后续问题使用本组上一轮实际回答；不喂标准历史答案，不跨组共享回答，也不使用付费模拟用户。保留逐轮成功和整段全部通过两种结果。

数字及侧重点变体按同一题族聚类，开发部分只算8个独立题族，不能声称34个独立样本。留出文件是公开、已由开发者编写和检查的候选集，不是密封测试集，也不能保证模型训练中未见过相似任务。本轮只验证了其Schema、fixture和标准答案合同，没有用真实模型运行留出题。当前样本规模不支持显著性优势声明；没有直接实现τ论文的pass^k估计。

| 轨道 | 无工具基线 | 两个Agent | 结论边界 |
|---|---|---|---|
| `--evidence-mode packet` | `llm_evidence`：获得相同冻结资料 | 同样资料、相同工具 | 检验阅读、计算和组织答案，取证过程已被旁路 |
| `--evidence-mode tools` | `llm_user_only`：只有用户材料、保存上下文和本组历史 | 从相同工具获取未预送的资料 | 检验端到端任务可完成性；胜过无工具基线不能等同于推理更强，仍需比较通用Agent |

两条轨道分别出报告，不混合成一个“优胜总分”。支持`--research-mode quick/deep`。quick沿用每任务最多4次请求、1600输出Token、90秒；deep使用配置中的12次、4096 Token、300秒。deep基准开启推理，GoldAgent按规划/综合/恢复阶段切换推理，这是待评测的执行策略差异；不能称为每个请求的推理模式完全相同。所有组仍受同一全局请求、预留输出、输入字符及总时间上限约束，重试也计数。

新增预算预检：真实模型实验的请求上限若低于“任务数×组数×重复数”的最低需求，在读取模型配置、发送请求之前拒绝执行。最低需求不等于充分预算，Agent可能每题调用多次。

主评分仍按最终回答，不奖励工具名、图节点或GoldAgent专有结构。保留数字、引用、协议、安全等分项与人工盲审材料。盲审包含本组对话历史，映射文件单独保存；尚未完成独立专家审核，有限规则不证明引用支持关系、金融合规或投资收益。

## 本次实际能力优化

新增`calculate_financial_expression`，通过业务服务复用已有受限Decimal/AST计算器，处理专用持仓、路径、MAE工具之外的表格增长率、加权成本和显式换算。只支持数字、括号、加减乘除与百分数字面量，不执行代码、变量、函数或幂；长度、AST节点、深度和数值幅度继续受限。输出保留精确十进制字符串及数值近似、声明单位和局限。

工具不查询行情、不验证输入来源或量纲、不产生价格预测/涨跌概率/交易动作。百分比结果需显式乘100，不能把百分数和比例混用；现有答案核验仍是有限核验，不会自动理解每个表格结论。工具描述、系统提示及中英文工具展示同步更新。同一个新工具也给通用Agent使用，不把能力差异建立在独占工具上。

这提高了确定性计算的可用范围；实现阶段仅做离线验证，随后完成的[10题真实MiMo试测](AGENT_BENCHMARK_V2_PILOT.md)仍未证明整体回答质量提升。现有持仓、收益路径和报告比较仍优先用专用服务，没有用通用算术替代金融业务规则。

## 运行与复现

```powershell
# 默认离线：两条轨道、两种模式分别运行；每次自动生成新目录
python -m evals.runners.agent_comparison --engine replay --dataset evals/datasets/gold_research_v2.jsonl --evidence-mode tools --research-mode deep

# 只准备10个代表任务（含完整三轮会话），零付费调用
python -m evals.runners.agent_comparison --engine model --prepare-only --dataset evals/datasets/gold_research_v2.jsonl --evidence-mode tools --case-ids research-table-growth-1,research-weighted-cost-1,research-currency-conversion-1,research-live-valuation-1,research-news-window-1,research-macro-outage-1,research-return-audit-1,research-history-correction-1-1,research-history-correction-1-2,research-history-correction-1-3 --max-model-calls 120 --max-output-tokens 192000 --max-input-chars 2000000 --wall-seconds 900
```

Windows可将python替换为`.\.venv\Scripts\python.exe`。完整会话必须整体选择，不能只选末轮。真实运行仍需本轮明确授权及`--allow-paid`；准备命令不是付费测试授权，也不构成金额封顶。不要把默认96次请求直接用于34题三组实验，最低就需102次。开发题未稳定前，不运行留出候选。

原始轨迹在已忽略的data/evals目录。inputs.json冻结原题、可见资料和工具fixture；逐行execution_input记录各组实际历史与可见packet。工具取证模式的完整fixture不进入模型资料。旧答案重评分也读取当时逐行可见输入及原组别，不拿另一组历史或新输入替换旧回答；原始文件不覆盖。

## 验证与尚未完成项

全量Python测试413项通过（1项已有警告）。新开发题四种组合完成408份脚本回放、覆盖完整；两个Agent的标准答案脚本合同均通过，无工具脚本在取证轨道的4道新闻题因引用未提供的来源而失败，记录保留，没有放宽引用检查。脚本知道答案，因此上述结果只检验执行/评分链，绝不是模型质量成绩。旧63题离线工作流63/63通过；前端24项单测、类型检查与构建通过，Python编译与差异检查通过；未运行浏览器交互测试或Docker构建。

本地记录（均位于已忽略的data/evals，不上传原始轨迹）：

- 新开发题矩阵：agent-comparison-20261116T035906-fab52d、20261116T035916-3ac035、20261116T035925-09181c、20261116T035935-18270c。
- 旧工作流：20261116T040330Z。
- 最终10题MiMo准备：agent-comparison-20261116T041534-df405e，零付费调用；输入SHA256为`987b3cfc231f8e0fedc77a730d17e642d7951eee811b1c1a2e641708a689d888`，代码SHA256为`ef0aa1c4893b16b76289eeb1d593e69d3ea6c7307bc24dc23341a7826aaa7df9`。这仅冻结quick取证轨道的候选配置，没有真实回答或模型成绩。
- 50题源文件固定UTF-8/LF，SHA256：`6771e64c3d9c86407c82cbeb449cdaf639a8fd3f43134d9f4c2d00d7ad15daa2`。换行固定后另跑8项数据集/执行器回归，全部通过。

其后在本轮预算授权下完成[10题真实MiMo取证轨道试测](AGENT_BENCHMARK_V2_PILOT.md)：30份回答覆盖完整、58次请求，原始合同成绩为普通LLM 0/10、通用Agent 4/10、GoldAgent 4/10。已核对冻结输入/代码、各组实际多轮历史与全部评分复现；同时发现三组均有格式提取误判、部分通过答案仍有时间计算错误，原始报告保留。不得将此分数当作完整正确率或模型优胜结论。

后续[评分修复与解释纠错](SCORER_AND_ANSWER_REPAIR.md)已完成：相同规则重算6轮150份冻结回答，最新取证10题为普通LLM 4/10、通用Agent 10/10、GoldAgent 9/10，无新增模型调用。算术工具补充核算步骤，纠错请求移除错误草稿，深度答案纠正关闭推理，持续失败保持未完成；463项Python测试通过。重评分不是新解释策略的真实效果成绩。

仍需：独立盲审、更多独立且由他人保管的未见题族、日期等事实漏检补充及必要消融；新解释策略尚待同条件真实复测。新题不替换旧成绩，也不与FinQA、FinanceBench或τ官方榜单横比。当前未证明GoldAgent优于普通LLM或同工具通用Agent；未推送或更新业务容器。
