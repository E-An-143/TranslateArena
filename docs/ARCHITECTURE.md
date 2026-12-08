# Translate Arena · 当前架构

## 组成

`main.py` 加载字体、数据目录、Bridge 与 QML。`arena/worker.py` 在独立线程运行 asyncio；Qt Signal 将进度返回主线程。Bridge 负责配置、状态、凭据读取、任务启动与历史保存。

`arena/models.py` 定义配置与任务快照，`arena/services/prompt_builder.py` 构造翻译和多维评审提示词，`translation_orchestrator.py` 编排并行任务，`judge_validation.py` 验证评审结果，`judge_scoring.py` 保存维度、权重与精确计算。

## 数据模型

| 模型 | 字段 |
| --- | --- |
| AgentConfig | id、route、cultural_direction、style |
| Settings | 三份 AgentConfig、A/B/C 与 LLM Judge 的 API 配置、`JudgePreferences`（评审开关、SystemOne 接口地址、模型及评估功能组合） |
| Candidate | id、status、text、reasoning、preview、error、usage |
| TranslationRecord | id、created_at、source、target_language、agents、candidates、stage、active_judges、judge（LLM）、llm_judge_status、llm_judge_error、systemone_judges（Clef/d3 各自独立结果）、Judge 思考与预览、耗时及用量 |

任务和候选均不含翻译模式、轮次或第二份译文。只有完整成功的模型输出写入 `Candidate.text`；增量思考与回答分别追加到 `reasoning` 和 `preview`。

## 唯一执行流程

1. A/B/C 同时收到原文、目标语言及各自的配置提示词，独立生成译文。
2. 等待当前候选任务全部完成，只将完整且非空的 `text` 提交给启用的评审器。
3. `LLM Judge`、`Clef` 和 `d3` 按设置并行评审，各自独立给出结果。全部停用时，只要已有可用译文，任务就直接完成。
   - **LLM Judge**：使用对话型流式接口返回各候选的四维评分，本地按 50/25/15/10 计算总分并在评审区标出最高分候选。
   - **SystemOne（AMD Token Factory，`POST /v1/systemone`，支持 `Clef` 和 `d3`）**为每份可用的候选译文和原文并发发送独立请求。每次请求包含四维评分问题，以及一个估计译文是否至少存在一处实质改变原意或遗漏关键信息的严重错误的 `noul` 问题。应用按得分排序。
4. 局部评审失败时保留其他评审器的成功结果；全部失败时进入 `judge_error`。阶段为 `ready`、`translating`、`judging`、`completed`，另有 `error`、`judge_error`、`cancelled` 与历史恢复时的 `interrupted`。

术语维度的适用性必须对所有候选一致。LLM Judge 统一不适用时移除该项并归一化权重，SystemOne 按各单路 `terminology_applicable` 平均概率（≥ 0.5）统一判定适用性。总分使用未舍入的 Decimal 比较，依次按总分和各维度分数排序。同分的 SystemOne 结果按严重翻译错误概率从低到高排序，其余同分按输入顺序处理。LLM 评分或候选不合法时最多请求一次 JSON 格式修复，失败则保留候选，可重新生成一路译文后自动评审。

## 流式、重试和取消

DeepSeek 预设和 OpenAI 格式使用 Chat Completions SSE，接受 `stop` 与 `[DONE]` 标记的非空输出。Anthropic 格式使用 Messages SSE，接受 `end_turn` 与 `message_stop` 标记的非空输出。适配器将思考和正文分开交给编排器。每路最多每 80 毫秒发布一次增量，完成后立即发布。[DeepSeek 流式接口](https://api-docs.deepseek.com/api/create-chat-completion/) · [OpenAI 流式接口](https://developers.openai.com/api/reference/resources/chat/subresources/completions/streaming-events) · [Anthropic 流式接口](https://platform.claude.com/docs/en/build-with-claude/streaming)

编排器为每个译者保存独立 Task。单路重试先关闭旧任务，再清空该路译文、思考、预览与用量并重新生成；其他任务继续。Judge 运行时换稿会取消旧评审，待新候选就绪后自动评审，旧裁决不能覆盖新结果。

启用的评审随翻译生成或单路重新生成自动执行。取消传播到正在运行的译者与 Judge 请求，保留已完成译文及未完成预览。

A/B/C 和 Judge 各自填写服务地址。连接时，应用根据生成端点的响应识别协议并查询模型列表。模型列表和最终识别出的地址一起保存。单轮任务启动时读取配置，翻译、评审、格式修复及该轮内的重试使用这份配置。任务结束后重新生成时读取当前设置。DeepSeek 预设使用 `max` 思考强度。自定义地址的裁决请求通过提示词要求 JSON，Judge 对各路接口使用同一套校验和修复流程。[OpenAI 模型列表接口](https://developers.openai.com/api/reference/resources/models/methods/list) · [Anthropic 模型列表接口](https://platform.claude.com/docs/en/api/models/list)

## 界面

QML 工作区依次展示原文、三位译者配置、三份预览与通栏评审区。翻译者标题没有操作按钮。窄窗口可切换 Agent，没有模式或轮次选择。

CandidateCard 生成时显示已收到的思考或译文预览，完成后显示完整译文。展开阅读根据返回内容显示思考与译文。主页为设置中启用的每个评审器渲染一张统一尺寸的 JudgeReview 卡片，各自展示四维打分或错译风险等结果。

JudgeAnalysis 在单 LLM 模式分区展示思考与输出。含 SystemOne 或多评审器时以等高卡片展示胜出者、四维评分、错译复核提示、术语适用概率、延迟与用量，并提供独立的 LLM 思考过程区。历史评审按生成时的风险口径显示。

所有放大按钮都由对应内容控制启用状态，空白或仅有占位状态时置灰禁用。翻译记录标题保持不变，多选入口在选择期间显示“退出多选模式”。只保留多选删除和对应确认弹窗，单条垃圾桶、直接清空历史及其后台入口均已移除。

## 存储

SQLite schema 6 仅保留 settings、history。旧版本升级在事务内清理停用表、保留并清理设置、删除旧历史，并在升级前保存快照。API 格式、地址和模型使用现有设置表，新增评审偏好与多评审器结果以向后兼容 JSON 字段保存，现有 schema 6 历史可直接恢复。Windows DPAPI 按角色、格式和 Base URL 加密保存凭据。SystemOne 的 AMD 默认地址沿用 `SystemOne.systemone.dpapi`，自定义地址使用各自的凭据文件。

Bridge 每 500 毫秒合并保存流式快照，在阶段或候选状态变化时立即保存；完成、错误和取消都会保存。恢复未完成任务时将其标记为 interrupted，运行候选标记为 cancelled，允许单路重试。

数据目录迁移使用 SQLite backup 包含 WAL 中的已提交数据，再复制凭据、日志与备份，原子更新启动指针；已有目标数据不被覆盖。
