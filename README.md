<p align="center">
  <img src="assets/logo.png" width="160" alt="麦情绪标志">
</p>

<p align="center">
  <a href="https://github.com/hedgehogovo/Mai-Emotion"><img src="https://img.shields.io/github/stars/hedgehogovo/Mai-Emotion?style=flat-square" alt="GitHub 星标"></a>
  <img src="https://img.shields.io/badge/license-GPL--3.0--or--later-2f7d32?style=flat-square" alt="许可 GPL-3.0-or-later">
  <img src="https://img.shields.io/badge/MaiBot-1.4.9%2B-4b8bbe?style=flat-square" alt="MaiBot 1.4.9 或更新版本">
  <img src="https://img.shields.io/badge/插件版本-0.1.2-ef6c00?style=flat-square" alt="插件版本 0.1.2">
</p>

<h1 align="center">麦情绪</h1>

<p align="center">MaiBot 的多维情绪插件，让麦麦的状态随着交谈和日程缓慢变化。</p>

## 功能

- 情绪概览用卡片展示愉悦度、唤醒度、掌控感、时间折线和近期变化。「当前情绪」根据三轴组合显示平静、欣喜、放松、失落、担忧等解读及强度。全局视图展示人设与日程，聊天视图叠加指定对象的反应。
- 独立的「参数配置」页提供中文标签、数值滑杆和统一保存。
- 从当前人设一键生成可编辑草稿。每个人设独立保存基线、反应敏感度、恢复速度、表达克制度和表达方式。
- 手动设置平台、会话、用户三元组的关系。联动开启时可回退到 MaiWeave 提供的关系等级。
- 开启 MaiWeave 联动后，概览展示当前活动、下一项安排、生活状态，以及所选对象的麦织关系、互动分数和生效等级。
- 可选在普通回复中追加一句克制的表达提示。原有回复意图、语气和其他插件提示继续由宿主管理。

## 更新日志

版本变更见 [更新日志](CHANGELOG.md)。

## 安装

1. 从 [GitHub Releases](https://github.com/hedgehogovo/Mai-Emotion/releases) 下载对应版本的源码包。在 MaiBot「插件扩展」上传 ZIP，或将解压后的内容放到实例的 `plugins/mai_emotion/`，确保该目录直接包含 `plugin.py` 和 `_manifest.json`。
2. 启动 MaiBot，在 WebUI 的「插件扩展」中启用「麦情绪」，然后打开侧栏「麦情绪」。
3. 打开「麦情绪 → 参数配置 → 人设档案」，点击「从当前人设生成」或手动调整滑杆，再点击「保存全部配置」。
4. 在「参数配置」按需开启「事件识别」「对话表达」「MaiWeave 联动」。事件识别与对话表达需要分别开启才能在对话中看到影响。MaiWeave 联动需要同一实例中已启用提供版本 `"1"` 只读接口的 MaiWeave。

最低要求为 MaiBot **1.4.9**、SDK **2.23.0**；侧栏需要支持 WebUI 页面协议 v2、自定义页面和结构化参数的 Dashboard（基线 **1.10.9**）。运行时依赖由宿主提供。

插件不锁定单一宿主或 SDK 版本。`9999.0.0` 是目前 Runner 要求填写的清单上限占位值，不是实测版本。新版若保留所用接口，无需仅为版本号更新插件；若移除或更改这些接口，仍需重新适配。参见 [MaiBot 清单文档](https://docs.maibot.chat/develop/plugin/manifest)。

用 ZIP 安装后，先按宿主提示加载插件，让 Runner 生成完整配置。如果先切换启停导致提示缺少 `plugin.config_version`，请在麦情绪的原始配置中为 `[plugin]` 补上 `config_version = "1.0.0"` 并保存。

## 设置

| 位置 | 设置 | 默认值与用途 |
| --- | --- | --- |
| 参数配置 | 常规 | 开启情绪状态计算，历史与去重记录默认保留 7 天 |
| 参数配置 | 事件识别 | 默认关闭。群聊限明确发给麦麦的消息，单路有界队列，每分钟最多 12 次，单次最多 600 字。单次评估和人设草稿默认各最多 1536 个输出词元 |
| 参数配置 | 情绪动力学 | 短期与慢速半衰期 5 分钟、2 小时。单事件每轴上限 0.18，同一对象 60 秒内每轴累计绝对增量上限 0.30 |
| 参数配置 | 对话表达 | 默认关闭。可调整表达强度、触发阈值和适用时限 |
| 参数配置 | MaiWeave 联动 | 默认关闭。日程默认 30 秒查询一次，独立偏移每轴最多 0.10 |
| 参数配置 | 人设档案 | 默认中性，可从人设生成草稿。使用当前人设的名称保存，每个具名人设独立 |
| 参数配置 | 手动人物关系 | 普通、熟悉、亲近、亲密的倍率依次为 0.75、0.90、1.05、1.20。可从最近对话对象带入 ID |

首次使用参数配置时会带入宿主已有设置。保存后，运行参数与档案、手动关系一起保存在插件数据目录。宿主配置页保留插件启停及原有 TOML 导入来源。

关系优先级为手动设置、MaiWeave 有效关系、普通。仅当发言人与事件有直接关系时使用其等级。停用 MaiWeave 后停止查询，已有日程偏移按时间自然归零。接口细节见 [MaiWeave 只读状态 API](https://github.com/ilworkcn/MaiWeave/blob/main/docs/%E5%8F%AA%E8%AF%BB%E7%8A%B6%E6%80%81API.md)。

麦织关系可从 MaiBot 已有私聊直接选择，群聊可按成员的平台账号查询。情绪历史仍以麦情绪记录的会话和对象为准。

## 模型与数据

状态采用 PAD 表示和多时间尺度结构。宿主模型标注事件事实，程序核对原文证据，并根据相关性、影响、可控性、角色敏感度和关系确定增量。事件增量以 80% 和 20% 分配到短期反应与慢速心境，按实际时间指数消退。每轴的短期反应和慢速心境分别限于 ±0.35 和 ±0.20，历史记录限幅后的实际增量。PAD 中文标签、半衰期和各项权重属于插件参数，模型识别和表达自然度随模型及人设变化。参考 [ALMA 多层情感模型](https://www.dfki.de/en/web/research/projects-and-publications/publication/1782/) 和 [EMA 事件评估过程模型](https://doi.org/10.1016/j.cogsys.2008.03.005)。

模型评估只在启用后处理截断的消息、人设摘要和短时缓存中的同对象引用文本。手动生成草稿会提交当前人设摘要。对话文本和证据片段仅短时驻留插件内存，SQLite 保存数值、事件类别、时间、消息去重标识和作用域。面板参数、档案、关系和历史存放于宿主的插件数据目录 `data/plugins/orxilv.mai_emotion/`。

聊天回复只读取已完成、匹配当前回复目标且未过期的评估结果。评估慢于宿主回复时，该轮沿用宿主原有表达。事实、求助、安慰、低置信输入和证据不足的反讽默认按宿主原有意图处理。

## 测试

在仓库根目录执行以下命令。

```powershell
python -m pip install -r requirements-dev.txt
python -B -m unittest discover -s tests -v
node --test tests/webui.test.cjs
git check-ignore --no-index config.toml
git ls-tree --name-only HEAD
```

在已配置模型的 MaiBot 实例中按以下顺序联调。

1. 打开「参数配置」，生成草稿，修改愉悦度或表达方式并保存。保存一条从当前对象带入的关系，重启后验证配置、档案和关系。
2. 开启事件识别，在测试会话中先建立「我们排练了一周的演出」这一共同目标，再发「我们排练一周的演出取消了」。群聊中明确 @ 麦麦。刷新侧栏并选择该对象，查看负向变化及后续回归。用「真的入选了」和「今天天气不错」对照正向与平静情景。
3. 对照开启和关闭对话表达，在克制、活泼两种人设中重复相同场景。确保原有角色风格稳定，事实问答和「我今天失业了」等安慰场景沿用适合当下的表达。用于对照的回复必须发生在相关评估完成后。
4. 开启 MaiWeave 联动，确认有效活动、全天候设置、睡眠结束、接口超时和开关关闭时的变化。用同群两位用户查看聊天反应的隔离情况。
5. 在两个浏览器标签编辑同一档案，分别保存以检查冲突提示。生成草稿期间切换 MaiBot 人设，也应拒绝旧草稿。

## 目录

```text
.
├── _manifest.json
├── CHANGELOG.md
├── plugin.py
├── config.py
├── emotion.py
├── appraisal.py
├── storage.py
├── maiweave.py
├── webui.json
├── webui/
│   ├── index.html
│   └── configuration.html
├── assets/icon.png
├── assets/logo.png
└── tests/
```

## 作者与许可

作者 **orxil.v**。本项目使用 GPL-3.0-or-later 许可，详见 [LICENSE](LICENSE)。
