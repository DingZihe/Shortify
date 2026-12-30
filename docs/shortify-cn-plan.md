# 中文技术视频剪辑开发计划

## 目标与基线

让创作者从一段有权处理的中文技术分享中，按具体问题剪出一条可以独立理解的短视频，并导出投稿素材。第一版以 B 站导入、按主题选片与修订、抖音投稿包为交付范围。

开发基线为小组仓库 DingZihe/Shortify 的 `1e16e4d`。下表以 OpenShorts 的 `436a065` 为对照版本。2026-12-05 核对时，OpenShorts 上游主分支已到 `896a0bf`，比对照版本多 16 个提交。两个项目的默认分支没有共同的 Git 祖先。以下结论来自源码比对，视频处理效果留待实测。

## 两种实现怎样得到成片

| 环节 | OpenShorts 对照版本 | Shortify 开发基线 |
|---|---|---|
| 选片决策 | 有对白时给转录窗口打分，然后用模型在入围窗口中精挑片段，程序将边界对齐到词级时间戳。 | 用本地规则给窗口打分并筛选。可选模型为已选窗口返回标题和分数。主流程按原候选顺序输出，模型不会改入选集合或起止时间。 |
| 缺少转录 | 支持用视觉模型分析无对白素材。 | 有音轨时按音频能量选窗，取不到有效窗口时沿时间轴均匀取段。没有转录时不生成对白字幕。 |
| 构图、字幕与修改 | 支持人脸跟踪、双人分屏、录屏布局、逐词字幕，以及按原视频时间段重剪。 | 提供背景虚化、居中裁剪和补边三种构图，支持烧录字幕和输出 SRT。其静态网页用于提交作业、查看结果和下载。 |
| 部署与工作流 | 有独立的前端仪表盘、REST、MCP、Webhook，以及对接社交平台的发布工具。 | FastAPI 同时提供静态页面和作业 API，按任务目录保存 JSON 状态，支持查询、取消和下载。默认 Docker 镜像关闭转录，无模型密钥也有选片路径。 |

Shortify 的规则可作为低成本参照，但其词密度正则只统计拉丁字母、数字和撇号，许多加分项只识别英文词，普通中文问号也不匹配英文问号规则。评测时应单列中文原始规则的表现。两个项目都有链接导入能力，此次没有验证 B 站链接在任何一方已经端到端可用。

代码证据：[Shortify 主流程](https://github.com/DingZihe/Shortify/blob/1e16e4d/shortify/pipeline.py) · [规则打分](https://github.com/DingZihe/Shortify/blob/1e16e4d/shortify/select/scoring.py) · [Shortify 使用说明](https://github.com/DingZihe/Shortify/blob/1e16e4d/README.md) · [OpenShorts 选片设计](https://github.com/mutonby/openshorts/blob/436a065/docs/architecture/clip-selection.md) · [OpenShorts 基线说明](https://github.com/mutonby/openshorts/blob/436a065/README.md)。

## 实施顺序与验收

1. **B 站素材导入。** 先用授权素材测试原版的 BV 链接、短链和带分 P 参数的链接，记录每类输入的成功、失败和实际下载的视频。沿用现有下载器和 URL 校验，优先修复可复现的问题。验收覆盖指定分 P 的标题、时长和音画完整性，以及链接不可用时通过原文件上传继续剪辑。
2. **按主题选片与修订。** 用户可以要求“用 45～60 秒讲清嘉宾放弃微服务的原因”。在 Shortify 的网页和作业 API 增加可选的主题参数。复用 [转录片段的起止时间](../shortify/select/types.py)，在[选片与渲染之间](../shortify/pipeline.py)加入修订步骤。模型可检索候选、回读相邻原文、提出新的片段边界或结束任务。程序校验时长与范围后再渲染，每个请求最多修订两轮。缺少转录时提示启用转录；素材缺少答案时给出原因。验收覆盖补回前提、候选跑题、素材无答案三类案例，保存候选时间戳和工具调用记录。
3. **投稿包导出。** 在人工预览、确认片段后，生成包含竖屏 MP4、封面、标题、简介与标签的下载包。检查视频可播放、中文文案与成片对应。后续取得应用权限与用户授权，再单独开发直接投稿和审核状态查询。[抖音投稿接口](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/create-video/video-create)
4. **对照评测。** 开发前按源视频划分调试集和留出集，第一轮目标为至少 10 段授权素材、30 条请求。同一素材和时长约束下，比较 Shortify 原有本地规则、单次主题提示、可回查修订三种方式，后两种使用同一模型。打乱输出顺序进行盲评，报告主题命中数、可独立理解数、直接采纳数及其分母，附每条成本、耗时和失败样例。只在完成实测后填写结果。

第一版完成后，可按评测暴露的问题选择下一项工作：术语误识别多时做中文术语表，录屏被裁掉关键信息时做重点区域构图，重剪耗时占比高时做阶段复用与恢复。

## 实施进展

2026-12-05，基线 `1e16e4d` 之上的改动，均已带测试提交：

| 计划项 | 状态 | 落点 |
|---|---|---|
| 中文规则打分（本计划指出的正则问题） | 已完成 | `shortify/select/scoring.py`、`select/types.py`（`words_in`）、`select/picker.py`；测试 `tests/test_chinese.py` |
| 按主题选片 | 已完成第一版 | `shortify/select/topic.py`（词项、加权、无命中提示）；API 的 `topic` 参数；测试 `tests/test_topic.py`、`tests/test_topic_pipeline.py` |
| 主题修订与边界调整 | 已完成第一版 | `shortify/select/revisions.py`（两轮、时长/范围/重叠校验、`NoAnswer`）；测试 `tests/test_revisions.py` |
| 投稿包导出 | 已完成 | `shortify/package.py`、`media/cover.py`、`GET /api/jobs/{id}/package`；测试 `tests/test_package.py` |
| B 站链接端到端 | 未验证（校验工具已加） | `python -m shortify.linkcheck <url>` 只取元数据，打印标题/时长/分 P/最高清晰度/是否有音轨，请求方式与下载一致；分 P、短链仍需按本计划用授权素材实测 |
| 对照评测 | 工具已完成，数据未采集 | `shortify/evaluate.py`（三种策略、盲评表、按模式汇总）；说明见 `docs/evaluation.md`；仍缺授权素材与 30 条请求 |

尚未覆盖的部分，与本计划一致：中文分词（标签仍是大词/二元组草稿）、重点区域构图、阶段复用。

外语视频的中文字幕和普通话配音另有实施计划，包含当前剪辑链路、语言处理流程和验收样例。[查看本地化计划](chinese-localization-plan.md)
