<p align="center">
  <img src="assets/logo.png" width="160" alt="麦情绪标志">
</p>

<p align="center">
  <a href="https://github.com/hedgehogovo/Mai-Emotion"><img src="https://img.shields.io/github/stars/hedgehogovo/Mai-Emotion?style=flat-square" alt="GitHub 星标"></a>
  <img src="https://img.shields.io/badge/license-GPL--3.0--or--later-2f7d32?style=flat-square" alt="许可 GPL-3.0-or-later">
  <img src="https://img.shields.io/badge/MaiBot-1.4.9-4b8bbe?style=flat-square" alt="MaiBot 1.4.9">
  <img src="https://img.shields.io/badge/插件版本-0.1.0-ef6c00?style=flat-square" alt="插件版本 0.1.0">
</p>

<h1 align="center">麦情绪</h1>

<p align="center">MaiBot 的多维情绪插件，让麦麦的状态随着交谈和日程缓慢变化。</p>

## 功能

- 展示愉悦度、唤醒度、掌控感、时间折线和近期变化。全局视图展示人设与日程，聊天视图另叠加指定对象的反应。
- 从当前人设一键生成可编辑草稿。每个人设独立保存基线、反应敏感度、恢复速度、表达克制度和表达方式。
- 手动设置平台、会话、用户三元组的关系。联动开启时可回退到 MaiWeave 提供的关系等级。
- 可选读取 MaiWeave 的当前活动、下一项安排与有效睡眠。精力和心情在面板中独立展示。
- 可选在普通回复中追加一句克制的表达提示。原有回复意图、语气和其他插件提示继续由宿主管理。

## 更新日志

### 0.1.0

- 首次实现 PAD 状态、事件评估、人设与关系编辑、回复表达和 MaiWeave 只读联动。

## 安装

1. 将本仓库内容放到 MaiBot 实例的 `plugins/mai_emotion/`，确保该目录直接包含 `plugin.py` 和 `_manifest.json`。
2. 启动 MaiBot，在 WebUI 的「插件扩展」中启用「麦情绪」，然后打开侧栏「麦情绪」。
3. 点击「从当前人设生成」，调整草稿数值后点击「保存档案和关系」。也可以直接手动填写。
4. 在 MaiBot 的插件配置页按需开启「事件识别」「对话表达」「MaiWeave 联动」。事件识别与对话表达需要分别开启才能在对话中看到影响。MaiWeave 联动需要同一实例中已启用提供版本 `"1"` 只读接口的 MaiWeave。

宿主集成使用 MaiBot **1.4.9**、其配套 Dashboard **1.10.9** 和 SDK **2.23.0** 的接口。运行时依赖由宿主提供。侧栏需要支持 WebUI 页面协议 v2、自定义页面和结构化参数的 Dashboard。参见 [MaiBot 插件文档](https://docs.maibot.chat/develop/plugin/)。

## 设置

| 位置 | 设置 | 默认值与用途 |
| --- | --- | --- |
| 宿主配置 | 常规 | 开启插件状态，历史与去重记录保留 7 天 |
| 宿主配置 | 事件识别 | 默认关闭。群聊限明确发给麦麦的消息，单路有界队列，每分钟最多 12 次，单次最多 600 字 |
| 宿主配置 | 情绪动力学 | 短期与慢速半衰期 5 分钟、2 小时。单事件每轴上限 0.18，同一对象 60 秒内每轴累计绝对增量上限 0.30 |
| 宿主配置 | 对话表达 | 默认关闭。可调整表达强度、触发阈值和适用时限 |
| 宿主配置 | MaiWeave 联动 | 默认关闭。日程默认 30 秒查询一次，独立偏移每轴最多 0.10 |
| 麦情绪侧栏 | 人设档案 | 默认中性，可从人设生成草稿。使用当前人设的名称保存，每个具名人设独立 |
| 麦情绪侧栏 | 手动人物关系 | 普通、熟悉、亲近、亲密的倍率依次为 0.75、0.90、1.05、1.20。可从最近识别的对象带入 ID |

关系优先级为手动设置、MaiWeave 有效关系、普通。仅当发言人与事件有直接关系时使用其等级。停用 MaiWeave 后停止查询，已有日程偏移按时间自然归零。接口细节见 [MaiWeave 只读状态 API](https://github.com/ilworkcn/MaiWeave/blob/main/docs/%E5%8F%AA%E8%AF%BB%E7%8A%B6%E6%80%81API.md)。

## 模型与数据

状态使用 ALMA 的 PAD 表示和多时间尺度结构，事件评估借鉴 EMA。宿主模型标注明确的事件事实，程序核对原文证据并根据相关性、影响、可控性、角色敏感度和关系确定增量。增量以 80% 和 20% 写入短期反应与慢速心境，各自按真实经过时间指数消退。限幅、半衰期、关系倍率和中文标注规则是插件的工程参数，表达自然度需结合实际模型和人设验收。参考 [ALMA 论文](https://citeseerx.ist.psu.edu/document?doi=679bfc64621dae3a2247be838d042643840961b3&repid=rep1&type=pdf) 和 [EMA 论文](https://stacymarsella.org/publications/pdf/EMA_Dynamics.pdf)。

模型评估只在启用后处理截断的消息、人设摘要和短时缓存中的同对象引用文本。手动生成草稿会提交当前人设摘要。对话文本和证据片段仅短时驻留插件内存，SQLite 保存数值、事件类别、时间、消息去重标识和作用域。档案、关系和历史存放于宿主的插件数据目录 `data/plugins/orxilv.mai_emotion/`，常规配置由宿主写入 `config.toml`。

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

1. 打开侧栏，生成草稿，修改愉悦度或表达方式并保存。保存一条从当前对象带入的关系，重启后验证档案和关系。
2. 开启事件识别，在测试会话中先建立「我们排练了一周的演出」这一共同目标，再发「我们排练一周的演出取消了」。群聊中明确 @ 麦麦。刷新侧栏并选择该对象，查看负向变化及后续回归。用「真的入选了」和「今天天气不错」对照正向与平静情景。
3. 对照开启和关闭对话表达，在克制、活泼两种人设中重复相同场景。确保原有角色风格稳定，事实问答和「我今天失业了」等安慰场景沿用适合当下的表达。用于对照的回复必须发生在相关评估完成后。
4. 开启 MaiWeave 联动，确认有效活动、全天候设置、睡眠结束、接口超时和开关关闭时的变化。用同群两位用户查看聊天反应的隔离情况。
5. 在两个浏览器标签编辑同一档案，分别保存以检查冲突提示。生成草稿期间切换 MaiBot 人设，也应拒绝旧草稿。

## 目录

```text
.
├── _manifest.json
├── plugin.py
├── config.py
├── emotion.py
├── appraisal.py
├── storage.py
├── maiweave.py
├── webui.json
├── webui/index.html
├── assets/logo.png
└── tests/
```

## 作者与许可

作者 **orxil.v**。本项目使用 GPL-3.0-or-later 许可，详见 [LICENSE](LICENSE)。
