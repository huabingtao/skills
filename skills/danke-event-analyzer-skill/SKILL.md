---
name: danke-event-analyzer-skill
description: "从《弹壳特攻队》安装包/解包资源（配置表/代码/多语言）中高速增量解包并逆向提取任意限时活动与版本排期的全景数值、官方规则与素材，写入数据库草稿（isPublished=false）并输出独立 Markdown 档案供小程序与 Web 端展示。当用户说'查下一个活动'、'分析下期活动'、'查活动数据'、'活动解包分析'、'活动数值提取'、'提取活动素材'、'梳理活动日程'、'解包新包入库'、'danke event analyze' 时触发。"
---

# danke-event-analyzer-skill

《弹壳特攻队》通用版本增量解包、活动日程梳理与多端数据入库技能。覆盖 **`最新安装包 -> 增量解包 -> 全量数据与规则提取 -> 写入数据库草稿(isPublished=false) -> 后台审核开启 -> C端(小程序/Web)展示`** 完整链路。

---

## 触发词

- "查出弹壳下一个活动" / "分析活动 X 的内容"
- "梳理某时间段的完整活动日程"
- "查活动数据 / 活动解包分析 / 活动数值提取"
- "给新版本安装包解包并更新活动日程/入库草稿"
- "/danke-event-analyzer" / "danke event analyze"

---

## 底层通用数据源与目标库

解包资源根目录：`/home/guagua/workspace/project/danke/danke-resource/`（新版本可指定对应 `extracted_<version>/tables/` 目录）。

| 配置文件 / 数据表 | 核心职责 |
| :--- | :--- |
| **`EventOpenTime.csv`** | 限时活动排期：活动 ID（col 0）、活动类型（col 1）、开启/结束 Unix 时间戳（col 5/6）、关联代币（col 13）、礼包/图标标识（col 17/18） |
| **`Item.csv`** | 道具字典：道具 ID（col 0）、图标名（col 5）、名称键（col 10）、描述键（col 11）、品阶（col 13） |
| **`Language.csv`** | 官方多语言表（col 0: Key, col 2: 简体中文），存放所有活动标题、官方简介、完整规则原文、概率公示及系统说明 |
| **`FestivalTask.csv`** | 活动任务线：`ConnectActivityId`（col 1）、任务类型（col 3）、目标阈值（col 4）、奖励道具及数量（col 6） |
| **`FestivalExChange.csv`** | 活动兑换商店：`ConnectActivityId`（col 1）、消耗代币（col 3）、限购次数（col 5）、兑换物品（col 6） |
| **`Reward.csv`** | 通用奖励字典：Reward ID（col 0）、物品与数量序列（col 2） |
| **玩法专属表 (`*Base.csv`, `*Reward.csv`, `*Rank.csv`)** | 各玩法的门票、单价、初始赠送、组合奖励、里程碑与排行榜分组奖励（映射见 [event_type_mapping.md](references/event_type_mapping.md)） |
| **系统与赛季排期表** | `Surpass.csv`（神炼开启）、`Collection.csv` / `CollectionStar.csv`（限定收藏品）、`LoginReward.csv`（登录狂欢）、`PushGift.csv`（推送礼包）、`BattlePassSeasonNew.csv` / `BattlePassNewShop.csv`（战令）、`RegionalActionBase.csv`（区域行动）、`EchoBattle.csv`（回响之战）、`EscapeSeason.csv`（逃离行动）、`guildShopTime.csv` / `guildShopNew.csv`（公会商店）、`FunctionCfgTime.csv`（系统解锁） |
| **目标数据库模型 (`danke-core`)** | `EventSchedule`（周期/主题活动）与 `StandaloneScheduleItem`（单日开启/系统节点），均含 `isPublished` 开关与完整 `payloadJson` |

---

## 通用自动化 CLI

```bash
# 1. 新安装包高速增量解包（16 核 + CRC32/SHA256 增量提图 + 26 域 Diff）
cd /home/guagua/workspace/project/danke/danke-resource && \
  .venv/bin/python3 scripts/incremental_analyzer.py --package <安装包路径> --old-dir extracted --new-dir extracted_new --extract-incremental

# 2. 按活动 ID 提取单个活动全量数据
python3 skills/skills/danke-event-analyzer-skill/scripts/analyze_event.py --main-id <主活动ID> --task-id <任务商店ID>

# 3. 按日期定位并分析当期活动
python3 skills/skills/danke-event-analyzer-skill/scripts/analyze_event.py --date <YYYY-MM-DD>

# 4. 扫描指定时间窗口内的单日开启/赛季/限定道具/预埋规则并写入开发环境数据库草稿（isPublished=0，不覆盖已发布条目）
python3 skills/skills/danke-event-analyzer-skill/scripts/sync_schedule_drafts.py \
  --tables-dir /home/guagua/workspace/project/danke/danke-resource/extracted_<version>/tables \
  --db-path /home/guagua/workspace/project/danke/danke-core/data/content.db \
  --start-date <YYYY-MM-DD> --end-date <YYYY-MM-DD>
```

---

## 标准端到端工作流（新包 -> 草稿入库 -> 人工审核发布）

### 一、增量解包（如提供了新安装包）
进入 `danke-resource` 运行 `incremental_analyzer.py --extract-incremental` 完成配置表解密、增量贴图导出与版本变更 Diff；如基于已解包目录，直接使用对应版本的 `extracted*/tables/`。

### 二、全范围时间戳与隐性规则扫描
给定目标时间窗口 `[start_date, end_date]`（转为 UTC+8 对应的 Unix Timestamp 区间）：
1. **全表时间戳扫描**：扫描 `EventOpenTime.csv` 及所有非 `Wave_*` 的 CSV 配置表，覆盖主题循环活动、装备神炼开启（`Surpass`）、限定收藏品（`Collection`）、登录福利（`LoginReward`）、推送礼包（`PushGift`）、战令/区域行动/回响之战/逃离行动/公会商店新赛季及系统功能时间解锁（`FunctionCfgTime`）。
2. **预埋与隐性内容检索**：全量检索 `Language.csv` 与版本增量变动项，即使新玩法暂未写入 `EventOpenTime` 时间戳（待热更排期），或新系统随活动商店首发而不走 `FunctionCfgTime`，也必须检出并明确标注当前状态。

### 三、必提取的 4 项核心展示数据（严格适配 C 端展示）
对检出的每一项活动或单日节点，必须全量解码以下字段（严禁遗漏或保留未解析的原始 ID）：
1. **标题**：官方完整中文标题（活动名 / 玩法名）。
2. **介绍**：优先取官方完整简介原文；若官方无独立简介，根据玩法机制客观总结 1~2 句简述（并标记“建议后台二次编辑”）。
3. **开启时间 / 时间段**：精确到日期时间（含兑换截止时间或生效周期）。
4. **活动详情全量数据**：
   - **玩法说明**：`Language.csv` 官方完整规则原文 + 组合奖励表/概率公示；
   - **排行榜**：是否有排行榜、分组与结算规则、完整分段奖励（无独立排行需明确注明）；
   - **任务与开箱节点**：各任务线档位产出 + `0 ~ 满箱` 关键开箱节点累计票数（含初始免费票）；
   - **里程碑**：全部档位阈值、道具中文名与数量；
   - **兑换商店 / 升级明细**：全量商品中文名、数量、消耗代币与限购（单日系统如神炼/化形/收藏品则提取各等级材料消耗与词条）；
   - **配图资源**：关联官方入口/道具图标与同机制历史实机参考图（校验路径有效，C 端使用时转为压缩 `.webp` 或静态资源 URL）。

### 四、写入数据库草稿与双格式留档
1. **数据库草稿入库（仅草稿，严禁自动上线）**：
   - 将提取结果转换为 `danke-core` 中 `EventSchedule` 与 `StandaloneScheduleItem` 所需的标准结构化 JSON（含 `title`、`oneLineTip`/`intro`、`startDate`、`endDate`、`redeemDate`、`hasRank`、`payloadJson`、`media`）；
   - 入库时**必须强制设置 `isPublished = false`（未开启状态）**，由用户在 `danke-admin/app/event-calendar` 审核修改并手动切换为 `isPublished = true` 后再对小程序和 Web 端展示；
   - **防覆盖保护**：若数据库同 ID 条目已由用户手动发布（`isPublished = true`），默认跳过覆盖（仅在显式指定强制刷新时更新）。
2. **Markdown 对照档案**：
   - 同步在 `project/danke/danke-wiki/events/` 生成/更新独立 `.md` 档案（`YYYY-MM-DD_名称.md`）与折叠式总览索引；
   - 标题不使用 Emoji；配图使用相对路径并用 `<img src="..." width="..." />` 控制预览尺寸，生成后校验零死链。

### 五、完成汇报要求
任务结束后向用户汇报：
1. 本次解包/扫描各环节耗时与版本变更清单；
2. 写入或更新到数据库的草稿条目清单（标题、时间段、是否缺省简介或配图待补）；
3. 待用户在 `danke-admin` 后台核对简介文案并手动切换 `isPublished = true` 的检查清单。

---

### 附录：弹壳全玩法模板中文对照与单票等效进度 (`scorePerTicket`)

入库 `EventSchedule` 时可按玩法表名自动写入 `scorePerTicket`（若留空，前端 `@danke/shared` 也会根据 `gameplayLabel` / `title` 自动匹配下表）：

| 游戏表名 (`*Base.csv`) | 中文玩法名称 | 单票等效进度 (`scorePerTicket`) | 说明 |
| :--- | :--- | :---: | :--- |
| `CastleAdventure` | 五卡组合探险（冰雪世界） | `1` | 1 票 = 1 进度 |
| `Dive` | 海底探险（深海寻宝） | `3` | 历史均值约 1 票 ≈ 3.0 进度 |
| `FloralTreasureHunt` | 花海/沙滩寻宝 | `1.4` | 8.8 万票实测均值 1.40 |
| `Puzzle` | 时光拼图 | `1.28` | 8.5 万票实测均值 1.28 |
| `CastleCards` | 古堡翻牌 | `1` | 1 票 = 1 进度 |
| `MatchRemove` | 相邻格子消除（金秋格子铺） | `1` | 1 票 = 1 进度 |
| `Plinko` | 物理弹球台（甜品弹球） | `1` | 1 票 = 1 进度 |
| `PathTreasure` | 15步路径寻宝（魔法阶梯） | `65.27` | 1.98 万骰实测均值 65.27 |
| `Bloxx` | 云端高塔（叠叠乐） | `5.5` | 历史均值约 1 票 ≈ 5.5 进度 |
| `FashionShow` | 时装秀（角色换装） | `1` | 1 票 = 1 进度 |
| `Monopoly` | 大富翁飞行棋（风筝幸运棋） | `1` | 1 骰 = 1 圈/进度 |
| `Appraise` | 五列连线工坊（鲜花/鉴宝） | `1` | 1 票 = 1 进度 |
| `TurntableBattle` | 转盘对战 | `1.45` | 历史均值约 1 票 ≈ 1.45 进度 |
| `RandomDefeat` | 随机讨伐 | `1.48` | 历史均值约 1 票 ≈ 1.48 进度 |
| `ColofulGem` | 炫彩宝石 | `1` | 1 票 = 1 进度 |
| `RainbowDice` | 彩虹骰子 | `1` | 1 骰 = 1 进度 |
| `SelectTurntable` | 自选转盘（末日之战） | `1` | 1 票 = 1 进度 |
| `TreasureHunting` | 同心圈层转盘（纽扣派对） | `0.0741` | 约 13.5 张券 = 1 进度（前 10 进度 6.5 张/进度） |
| `Fish` | 垂钓狂欢（钓鱼） | `null` | 按鱼重计分，不估算线性补钻 |
| `Bingo` | 宾果连线（剧院盛典） | `null` | 按连线随机计分，不估算线性补钻 |
