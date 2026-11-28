#!/usr/bin/env python3
"""
Generic schedule extractor & dev-DB draft sync tool for danke-event-analyzer-skill.

Placement rules:
1. EventSchedule (定番活动): reads existing EventSchedule date windows [startDate, endDate] from DB.
2. Single-date openings (endDate is None) that fall inside an EventSchedule [startDate, endDate]
   are folded into that EventSchedule's payloadJson.subItems[] (removed from StandaloneScheduleItem).
3. Continuous multi-day items (endDate is not None) OR single-date items outside all EventSchedule
   windows are placed at the same level in StandaloneScheduleItem with isPublished = 0 (draft).
4. Full unabridged details (rules, triggers, all levels, all rewards, all 97 shop items, combos)
   are preserved so the editor can review and trim in danke-admin.
"""

import argparse
import csv
import datetime
import json
import re
import shutil
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional, Tuple

TZ_BJT = datetime.timezone(datetime.timedelta(hours=8))


def load_csv(tables_dir: Path, filename: str) -> List[List[str]]:
    path = tables_dir / filename
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        return list(csv.reader(f))


def ts_to_date(ts_str: str) -> str:
    return datetime.datetime.fromtimestamp(int(ts_str), TZ_BJT).strftime("%Y-%m-%d")


class TableDecoder:
    def __init__(self, tables_dir: Path):
        self.tables_dir = tables_dir
        self.lang: Dict[str, str] = {
            r[0]: (r[2] if len(r) > 2 else "")
            for r in load_csv(tables_dir, "Language.csv")
            if r
        }
        self.items: Dict[str, List[str]] = {
            r[0]: r for r in load_csv(tables_dir, "Item.csv") if r
        }
        self.rewards: Dict[str, List[str]] = {
            r[0]: r for r in load_csv(tables_dir, "Reward.csv") if r
        }
        self.shop: Dict[str, List[str]] = {
            r[0]: r for r in load_csv(tables_dir, "Shop.csv") if r
        }
        self.entities: Dict[str, str] = {
            r[0]: r[1] for r in load_csv(tables_dir, "Entity.csv") if r and len(r) > 1
        }
        self.equip_feat: Dict[str, str] = {
            r[0]: r[3]
            for r in load_csv(tables_dir, "EquipFeature.csv")
            if r and len(r) > 3
        }

    def text(self, key: str, fallback: str = "") -> str:
        return self.lang.get(str(key), fallback or str(key))

    def clean_lines(self, raw: str) -> List[str]:
        return [ln.strip() for ln in raw.replace("\\n", "\n").splitlines() if ln.strip()]

    def item_name(self, iid: str) -> str:
        r = self.items.get(str(iid))
        if not r:
            return f"道具({iid})"
        raw = self.lang.get(r[10], r[10]) or f"道具({iid})"
        return re.sub(r"</?color[^>]*>", "", raw)

    def parse_reward_str(self, s: str) -> str:
        if not s:
            return ""
        out = []
        for part in s.split("|"):
            kv = part.split("Ⓑⓗ")
            if len(kv) >= 2:
                out.append(f"{self.item_name(kv[0])}×{kv[1]}")
        return "、".join(out)


def extract_all_items(dec: TableDecoder, start_date: str, end_date: str) -> List[dict]:
    """
    Returns unified item dicts:
      {id, title, icon, startDate, endDate, categoryLabel, highlights, bullets, placement_hint}
    """
    results: List[dict] = []
    start_ts = int(datetime.datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=TZ_BJT).timestamp())
    end_ts = int(datetime.datetime.strptime(end_date, "%Y-%m-%d").replace(tzinfo=TZ_BJT).timestamp()) + 86399

    # 1. PushGift (scheduled event gift packs)
    pg_rows = [
        r
        for r in load_csv(dec.tables_dir, "PushGift.csv")
        if r and len(r) > 22 and r[4].isdigit() and start_ts <= int(r[4]) <= end_ts
    ]
    if pg_rows:
        by_group: Dict[str, List[List[str]]] = {}
        for r in pg_rows:
            by_group.setdefault(r[1], []).append(r)
        for gid, rows in by_group.items():
            s_date = min(r[7].split("|")[0][:10] for r in rows)
            e_date = max(r[7].split("|")[1][:10] for r in rows)
            title = "黑五特惠礼包" if gid == "50074" else f"{rows[0][3]}（{gid}）"
            bullets = [
                f"【活动介绍】黑五限时每日特惠直购礼包，共持续 5 天（{s_date} ~ {e_date}），每日轮换 4 档不同主题礼包（零件 / 装备 / 配件 / 宠物与特工 / 收藏品）。（简述供后台编辑）",
                f"【基础参数】推送组 ID：{gid} | 每日 00:00 刷新，共 {len(rows)} 档配置。",
                "【5 天 20 档礼包全量明细】",
            ]
            for r in rows:
                s = dec.shop.get(r[21], [])
                rmb = s[9] if len(s) > 9 else "?"
                usd = s[7] if len(s) > 7 else "?"
                rw = dec.rewards.get(r[20], [])
                txt = dec.parse_reward_str(rw[2]) if len(rw) > 2 else ""
                bullets.append(f"• {r[7].split('|')[0][:10]} ¥{rmb} (${usd})：{txt}")
            results.append(
                {
                    "id": f"st-{s_date.replace('-', '')}-pushgift-{gid}",
                    "title": title,
                    "icon": "/game-assets/events/2026-11-27_black-friday/blackfive-title-icon.webp",
                    "startDate": s_date,
                    "endDate": e_date,
                    "categoryLabel": "限时礼包",
                    "highlights": [
                        {"name": "核心自选宝箱", "shortName": "核心自选", "icon": "/game-assets/items/cores/relic-core.webp"},
                        {"name": "神炼核心", "shortName": "神炼核心", "icon": "/game-assets/items/cores/transmute-core.webp"},
                        {"name": "至宝收藏品自选", "shortName": "至宝自选", "icon": "/game-assets/items/chests/supreme-collectible-choice-chest.webp"},
                    ],
                    "bullets": bullets,
                }
            )

    # 2. Limited Collectibles (single-date opening)
    col_assets = {
        "7294": (
            "/game-assets/events/2026-11-28_ice-world-adventure/collectible-micro-void-amber.webp",
            "《冰雪世界探险》（11-28 ~ 12-02）第 6/7 档里程碑（600/750 进度各 ×1）及兑换商店（6300 雪花，限 4 次）",
        ),
        "7295": (
            "/game-assets/events/2026-12-16_button-party/collectible-dominion-scepter.webp",
            "《纽扣派对》（12-16 ~ 12-20）第 6/7 档里程碑（30/35 进度各 ×1）及兑换商店（8400 购物纸袋，限 4 次）",
        ),
    }
    star_rows = load_csv(dec.tables_dir, "CollectionStar.csv")
    for r in load_csv(dec.tables_dir, "Collection.csv"):
        if r and len(r) > 18 and r[18].isdigit():
            ts = int(r[18])
            if start_ts <= ts <= end_ts:
                cid = r[0]
                cname = dec.text(r[4])
                cdesc = dec.text(r[5])
                od = ts_to_date(r[18])
                cicon, csource = col_assets.get(
                    cid,
                    ("/game-assets/items/chests/excellent-collectible-choice-pack.webp", "当期限定活动产出"),
                )
                stars = [sr for sr in star_rows if sr and sr[0].startswith(f"{cid}0")]
                bullets = [
                    f"【官方介绍】{cdesc}（品阶 7 史诗限定收藏品 | 收藏品 ID：{cid} | 碎片 ID：{r[8]}）",
                    f"【开启时间】{od} 00:00 正式上线",
                    f"【获取途径】{csource}",
                    "【1~6 星完整升星消耗与解锁属性】",
                ]
                for sr in stars:
                    cost = dec.parse_reward_str(sr[5])
                    feat = dec.equip_feat.get(sr[9], "") if len(sr) > 9 and sr[9] else ""
                    feat_zh = (
                        feat.replace('"FinalMaxHp":2000', "最终生命 +2000")
                        .replace('"FinalAp":500', "最终攻击 +500")
                    )
                    feat_txt = f" → 解锁属性：{feat_zh}" if feat else " → 基础收集与升星战力提升"
                    bullets.append(f"• {sr[1]} 星：消耗 {cost}{feat_txt}")
                bullets.append("【满星累计消耗】对应碎片 ×180（每星固定 30 碎片），累计解锁最终生命 +2000、最终攻击 +500。")
                results.append(
                    {
                        "id": f"sub-{od.replace('-', '')[4:]}-col-{cid}",
                        "title": f"限定收藏品：{cname}",
                        "icon": cicon,
                        "startDate": od,
                        "endDate": None,
                        "categoryLabel": "配件 · 收藏品",
                        "highlights": [{"name": cname, "shortName": cname, "icon": cicon}],
                        "bullets": bullets,
                    }
                )

    # 3. SPetSkin (异宠化形: single-date opening with FashionShow 2026-12-04)
    spet_skin_rule = dec.text("61005")
    spet_skin_levels = load_csv(dec.tables_dir, "SPetSkinLevel.csv")
    spet_skins = [r for r in load_csv(dec.tables_dir, "SPetSkin.csv") if r and r[0].isdigit() and r[8]]
    fs_has_skin = any(
        r[1] == "20260908" and "24001001" in r[6]
        for r in load_csv(dec.tables_dir, "FestivalExChange.csv")
        if r and len(r) > 6
    )
    if fs_has_skin and spet_skins and start_date <= "2026-12-04" <= end_date:
        bullets = [
            "【上线与获取说明】2026-12-04 00:00 随《时装秀》活动同步开启异宠化形系统！《时装秀》兑换商店首发【异世宠物化形碎片自选礼包】（消耗 50 高级时尚徽章，限购 5 次）。",
            "【官方完整规则原文（Language[61005]）】",
            *dec.clean_lines(spet_skin_rule),
            "【3 款首发化形消耗与 Lv.1 ~ Lv.8 完整词条】",
            "通用升满总消耗（单款 Lv.1 解锁 ~ Lv.8）：对应化形碎片 ×240（解锁 40 + 升级 200）+ 异宠核心 ×10。",
        ]
        skin_meta = {
            "1002": ("警长咕咕鸡（咕咕鸡专属）", "暴击率 +30%、暴击伤害 +90%、异宠共鸣增伤 +30%、普通羽毛伤害 +30%、怒火骤雨伤害 +30%"),
            "2002": ("玩偶装卡皮（卡皮专属）", "技能伤害 +120%、异宠共鸣增伤 +30%、流浪长剑伤害 +45%、魔剑坠落伤害 +30%"),
            "3002": ("海军噗噗豚（噗噗豚专属）", "对中毒目标伤害 +75%、对虚弱目标伤害 +75%、异宠共鸣增伤 +30%、神经毒素光环伤害 +90%、超级毒素光环对 Boss 伤害 +60%"),
        }
        for sr in spet_skins:
            sid = sr[0]
            sname, summary = skin_meta.get(sid, (sid, ""))
            lvs = [lv for lv in spet_skin_levels if lv and lv[2] == sid]
            bullets.append(f"▼ {sname}｜满级累计：{summary}")
            for lv in lvs:
                cost = dec.parse_reward_str(lv[5]) or "对应化形碎片×40（激活）"
                bullets.append(f"  - Lv.{lv[1]}（{cost}）：{dec.text(lv[4])}")
        results.append(
            {
                "id": "sub-1204-pet-morph",
                "title": "异宠化形系统开启",
                "icon": "/game-assets/events/2026-12-04_fashion-show/spet-form-shard-choice.webp",
                "startDate": "2026-12-04",
                "endDate": None,
                "categoryLabel": "宠物 · 特工",
                "highlights": [
                    {"name": "异世宠物化形碎片自选礼包", "shortName": "化形碎片", "icon": "/game-assets/events/2026-12-04_fashion-show/spet-form-shard-choice.webp"},
                    {"name": "异宠核心", "shortName": "异宠核心", "icon": "/game-assets/items/cores/xeno-pet-core.webp"},
                ],
                "bullets": bullets,
            }
        )

    # 4. EscapeSeason (continuous multi-day season)
    escape_rule1 = dec.text("8012")
    escape_rule2 = dec.text("8256")
    for r in load_csv(dec.tables_dir, "EscapeSeason.csv"):
        if r and r[0].isdigit() and r[3].isdigit():
            ts = int(r[3])
            if start_ts <= ts <= end_ts:
                sd = ts_to_date(r[3])
                ed = ts_to_date(r[4])
                bullets = [
                    f"【赛季介绍】逃离行动第 {r[0]} 赛季于 {sd} 00:00 ~ {ed} 23:59 开启（赛季结束后额外保留 1 天奖励兑换期；本赛季重置上期临时装备、天赋与难度进度）。",
                    "【官方完整基础规则原文（Language[8012]）】",
                    *dec.clean_lines(escape_rule1),
                    "【官方侵蚀模式规则原文（Language[8256]）】",
                    *dec.clean_lines(escape_rule2),
                ]
                results.append(
                    {
                        "id": f"st-{sd.replace('-', '')}-escape-s{r[0]}",
                        "title": f"逃离行动 第{r[0]}赛季",
                        "icon": "/game-assets/items/cores/relic-core.webp",
                        "startDate": sd,
                        "endDate": ed,
                        "categoryLabel": "玩法赛季",
                        "highlights": [],
                        "bullets": bullets,
                    }
                )

    # 5. Surpass (SS Boots single-date opening)
    triggers = {r[0]: dec.text(r[1]) for r in load_csv(dec.tables_dir, "SurpassTrigger.csv") if r and len(r) > 1}
    surpass_levels = load_csv(dec.tables_dir, "SurpassLevel.csv")
    part_names = {"1": "武器", "2": "项链", "3": "手套", "4": "衣服", "5": "腰带", "6": "鞋子（冰霜战靴）"}
    for r in load_csv(dec.tables_dir, "Surpass.csv"):
        if r and len(r) > 6 and r[6].isdigit():
            ts = int(r[6])
            if start_ts <= ts <= end_ts:
                od = ts_to_date(r[6])
                pname = part_names.get(r[1], f"部位{r[1]}")
                tlist = [triggers.get(tid, tid) for tid in r[3].split("|") if tid]
                lvs = [lv for lv in surpass_levels if lv and len(lv) > 8 and lv[1] == r[1]]
                bullets = [
                    f"【系统开启介绍】{od} 00:00 正式解锁 SS 装备「{pname}」异星神炼系统（配置 ID：{r[0]}）。神炼技能【冰风之翼】附带冰缓增伤、冰霜血脉、护盾增伤与生命加成。",
                    "【同步供给来源】同日开启的《风筝幸运棋》（12-10 ~ 12-14）里程碑第 12~23 档密集投放共 9 颗神炼核心。",
                    "【解包触发条件池（5 选机制）】",
                    *[f"• {t}" for t in tlist],
                    "【Lv.1 ~ Lv.13 全等级升级消耗与技能词条】",
                ]
                for lv in lvs:
                    desc = "；".join(dec.clean_lines(dec.text(lv[8])))
                    bullets.append(f"• Lv.{lv[2]}（{dec.parse_reward_str(lv[5])}）：{desc}")
                results.append(
                    {
                        "id": f"sub-{od.replace('-', '')[4:]}-boots-forge",
                        "title": f"SS{pname.split('（')[0]}异星神炼开启",
                        "icon": "/game-assets/events/2026-12-10_kite-lucky-chess/ss-glacial-warboots.webp",
                        "startDate": od,
                        "endDate": None,
                        "categoryLabel": "装备 · 载具",
                        "highlights": [
                            {"name": "SS冰霜战靴", "shortName": "SS战靴", "icon": "/game-assets/events/2026-12-10_kite-lucky-chess/ss-glacial-warboots.webp"},
                            {"name": "神炼核心", "shortName": "神炼核心", "icon": "/game-assets/events/2026-12-10_kite-lucky-chess/surpass-core.webp"},
                        ],
                        "bullets": bullets,
                    }
                )

    # 6. DiamondCarnival (continuous multi-day window)
    login_rows = load_csv(dec.tables_dir, "LoginReward.csv")
    for r in load_csv(dec.tables_dir, "EventOpenTime.csv"):
        if r and r[0].isdigit() and len(r) > 17 and r[1] == "5" and r[5].isdigit():
            ts = int(r[5])
            if start_ts <= ts <= end_ts:
                eid = r[0]
                sd = ts_to_date(r[5])
                ed = ts_to_date(r[6])
                days = [lr for lr in login_rows if lr and len(lr) > 5 and lr[1] == eid]
                bullets = [
                    f"【活动介绍】12 月钻石狂欢登录福利！在 {sd} 00:00 ~ {ed} 23:59 窗口期内登录即可解锁，解锁后持续 15 天。",
                    "【官方规则原文】",
                    "1. 在活动开放窗口期间登录游戏，即可解锁活动；",
                    "2. 活动解锁后会持续 15 天，在 15 天内每登录 1 天即可领取奖励；",
                    "3. 购买超级福利可领取更多奖励哦！",
                    "【付费档位】基础钻石狂欢令牌 ¥128（$19.99，7日合计 45,000 钻） | 高级钻石狂欢令牌 ¥198（$29.99，7日合计 67,500 钻） | 免费档 7 日合计 1,180 钻",
                    "【每日登录领钻全表（LoginReward.csv）】",
                ]
                for d in days:
                    bullets.append(
                        f"• 第 {d[2]} 天：免费 {dec.parse_reward_str(d[3])} ｜ 基础令牌 {dec.parse_reward_str(d[4])} ｜ 高级令牌 {dec.parse_reward_str(d[5])}"
                    )
                results.append(
                    {
                        "id": f"st-{sd.replace('-', '')}-diamond-carnival-{eid}",
                        "title": "12月钻石狂欢",
                        "icon": "/game-assets/events/2026-12-10_diamond-carnival/diamond-box-special.webp",
                        "startDate": sd,
                        "endDate": ed,
                        "categoryLabel": "登录福利",
                        "highlights": [{"name": "钻石", "shortName": "钻石", "icon": "/game-assets/events/2026-12-10_diamond-carnival/diamond-box-special.webp"}],
                        "bullets": bullets,
                    }
                )

    # 7. BattlePass + RegionalAction + EchoBattle synchronized multi-day season
    bp_rule = dec.text("14181")
    reg_rule1 = dec.text("3895")
    reg_rule2 = dec.text("800205")
    echo_rule = dec.text("4806")
    bp_shop = [r for r in load_csv(dec.tables_dir, "BattlePassNewShop.csv") if r and r[0].isdigit()]
    reg_zones = {r[0]: r for r in load_csv(dec.tables_dir, "RegionalActionZone.csv") if r and r[0].isdigit()}
    for r in load_csv(dec.tables_dir, "BattlePassSeasonNew.csv"):
        if r and r[0].isdigit() and r[1].isdigit():
            ts = int(r[1])
            if start_ts <= ts <= end_ts:
                sid = r[0]
                sd = ts_to_date(r[1])
                ed = ts_to_date(r[2])
                echo_row = next(
                    (er for er in load_csv(dec.tables_dir, "EchoBattle.csv") if er and er[0] == sid),
                    None,
                )
                reg_row = next(
                    (rr for rr in load_csv(dec.tables_dir, "RegionalActionBase.csv") if rr and rr[3] == r[1]),
                    None,
                )
                bullets = [
                    f"【赛季介绍】{sd} 00:00 ~ {ed} 23:59 同步刷新战令第 {sid} 赛季、区域行动新赛季与末世回响第 {sid} 赛季。",
                    f"【战令第 {sid} 赛季官方完整规则原文（Language[14181]）】",
                    *dec.clean_lines(bp_rule),
                    "【战令令牌币产出统计（BattlePassRewardNew 第 53 赛季 30 级汇总）】每种战令（装备/配件/特工）：免费档 0 枚 / 进阶战令 69 枚 / 豪华战令 114 枚。",
                    "【新版战令商店全量 15 项清单（BattlePassNewShop.csv）】",
                    *[
                        f"• #{bs[0]} {dec.parse_reward_str(bs[3])} — 消耗 {dec.parse_reward_str(bs[2])}（限 {bs[4]} 次）"
                        for bs in bp_shop
                    ],
                    "【区域行动官方完整规则原文（Language[3895 & 800205]）】",
                    *dec.clean_lines(reg_rule1),
                    *dec.clean_lines(reg_rule2),
                ]
                if reg_row:
                    zids = reg_row[1].split("|")
                    bullets.append(f"【区域行动第 {reg_row[0]} 赛季区域列表】")
                    for zid in zids:
                        zr = reg_zones.get(zid)
                        if zr:
                            zname = dec.text(zr[2], "")
                            missions = zr[1].split("|")
                            bullets.append(f"• 区域 {zid}（共 {len(missions)} 关）" + (f"：含奖励 {zname}" if zname and zname != zid else ""))
                if echo_row:
                    bullets.append(f"【末世回响第 {sid} 赛季官方完整规则原文（Language[4806]）】")
                    for ln in dec.clean_lines(echo_rule):
                        bullets.append(ln.replace("{0}", sid).replace("{1}", f"{sd}~{ed}"))
                    boss_ts = echo_row[10].split("|")
                    boss_ents = echo_row[7].split("|")
                    bullets.append("【末世回响第 53 赛季 10 轮 Boss 轮换时间表】")
                    for i, (bt, be) in enumerate(zip(boss_ts, boss_ents), 1):
                        bullets.append(f"• 第 {i} 轮（{ts_to_date(bt)} 00:00）：{dec.entities.get(be, be)}（实体 ID {be}）")

                results.append(
                    {
                        "id": f"st-{sd.replace('-', '')}-season-{sid}",
                        "title": f"战令{sid} / 区域行动 / 回响{sid}新赛季",
                        "icon": "/game-assets/events/2026-12-17_season-53-battlepass-echo-regional/bp-mainicon.webp",
                        "startDate": sd,
                        "endDate": ed,
                        "categoryLabel": "玩法赛季",
                        "highlights": [
                            {"name": "武器战令积分", "shortName": "武器令牌", "icon": "/game-assets/events/2026-12-17_season-53-battlepass-echo-regional/bp-exchange_battlepass1.webp"},
                            {"name": "配件战令积分", "shortName": "配件令牌", "icon": "/game-assets/events/2026-12-17_season-53-battlepass-echo-regional/bp-exchange_battlepass2.webp"},
                            {"name": "特工战令积分", "shortName": "特工令牌", "icon": "/game-assets/events/2026-12-17_season-53-battlepass-echo-regional/bp-exchange_battlepass3.webp"},
                        ],
                        "bullets": bullets,
                    }
                )

    # 8. GuildShop refresh (ALL 97 items, no truncation!)
    gs_map = {r[0]: r for r in load_csv(dec.tables_dir, "guildShopNew.csv") if r and r[0].isdigit()}
    for r in load_csv(dec.tables_dir, "guildShopTime.csv"):
        if r and r[0].isdigit() and r[1].isdigit():
            ts = int(r[1])
            if start_ts <= ts <= end_ts:
                sd = ts_to_date(r[1])
                ed = ts_to_date(r[2])
                gids = r[3].split("|")
                bullets = [
                    f"【商店刷新介绍】公会商店第 {r[0]} 期于 {sd} 00:00 ~ {ed} 23:59 开放（持续 28 天），共上架 {len(gids)} 项分级限购商品，按公会等级/段位分层解锁。",
                    f"【第 {r[0]} 期全部 {len(gids)} 项商品清单（guildShopNew.csv）】",
                ]
                for idx, gid in enumerate(gids, 1):
                    gr = gs_map.get(gid)
                    if gr:
                        cp = gr[2].split("|")
                        cstr = f"{dec.item_name(cp[0])}×{cp[1]}" if len(cp) >= 2 else gr[2]
                        bullets.append(f"• #{idx} [{gr[1]}] {dec.parse_reward_str(gr[3])} — {cstr}（限 {gr[4]} 次）")
                results.append(
                    {
                        "id": f"st-{sd.replace('-', '')}-guild-shop-{r[0]}",
                        "title": f"公会商店 第{r[0]}期刷新",
                        "icon": "/game-assets/items/keys/edf-key.webp",
                        "startDate": sd,
                        "endDate": ed,
                        "categoryLabel": "商店刷新",
                        "highlights": [],
                        "bullets": bullets,
                    }
                )

    # 9. Pre-embedded rules in Language.csv without confirmed EventOpenTime date
    bargain_title = dec.text("507901", "")
    bargain_rules = dec.text("507902", "")
    if bargain_title and bargain_rules:
        results.append(
            {
                "id": "st-541-bargain-sale-pending",
                "title": f"{bargain_title}（待热更排期）",
                "icon": "/game-assets/items/chests/activity-chest-purple-open.webp",
                "startDate": end_date,
                "endDate": None,
                "categoryLabel": "预埋待热更",
                "highlights": [
                    {"name": "核心自选宝箱", "shortName": "核心自选", "icon": "/game-assets/items/cores/relic-core.webp"}
                ],
                "bullets": [
                    "【排期状态提示】5.4.1 客户端 Language.csv(507901~507917) 已预埋完整规则，但 EventOpenTime 与 SpecialDiscountGiftReward 尚未配置 12 月开启日期与 3 期礼包明细，暂以 12-31 占位，待热更后填入真实日期再发布。",
                    "【玩法机制简介】共 3 期、每期 7 个礼包（含 1 免费 + 1 钻石），可通过公会/好友/玩家 ID 砍价 5 次或消耗 5 张超值折扣券以最低价购买。",
                    "【官方完整 8 条规则原文（Language[507902]）】",
                    *dec.clean_lines(bargain_rules),
                ],
            }
        )

    return results


def enrich_theme_combo_and_media(dec: TableDecoder, cur: sqlite3.Cursor) -> None:
    """Attach unpacked combo rules and synced /game-assets/events/ gameplay media for 5.4.1 theme events."""
    media_updates = {
        "20260904": (
            "/game-assets/events/2026-11-28_ice-world-adventure/gameplay-flip-ref.webp",
            "同机制翻牌组合（古堡卡牌）实机界面参考",
            ["【组合雪花奖励】五星连珠(5同)=160雪花｜四重镜像(4同)=100雪花｜三维二维链接(3同+1对)=60雪花｜三维宇宙(3同)=20雪花｜双重二维叠加(2对)=10雪花"],
        ),
        "20260907": (
            "/game-assets/events/2026-12-04_fashion-show/bg_center.webp",
            "时装秀主界面解包底图参考",
            [
                "【搭配组合奖励】同数机动小队(5同数)=160徽章+16高徽｜五重连续分身(1角色5连号)=150徽章+15高徽｜五重普通分身(1角色5非连)=100徽章+10高徽｜四同数小队=80徽章+8高徽｜三同+1对=40徽章+4高徽｜连续机动小队=30徽章+3高徽｜三同数=10徽章+1高徽｜双重镜像(2对)=8徽章｜普通镜像(1对)=5徽章｜散兵游勇=2徽章"
            ],
        ),
        "20260910": (
            "/game-assets/events/2026-12-10_kite-lucky-chess/gameplay-monopoly-ref-1.webp",
            "同机制大富翁飞行棋实机界面参考",
            [],
        ),
        "20260913": (
            "/game-assets/events/2026-12-16_button-party/gameplay-button-party-ref-1.webp",
            "同机制圈层翻格寻宝实机界面参考",
            [],
        ),
    }

    for main_id, (gp_img, gp_cap, extra_rules) in media_updates.items():
        row = cur.execute("SELECT payloadJson FROM EventSchedule WHERE mainId=?", (main_id,)).fetchone()
        if not row:
            continue
        payload = json.loads(row[0])
        media = payload.get("media") or {}
        if not media.get("gameplayImage") or media.get("gameplayImage") == "/game-assets/events/2026-12-04_fashion-show/bg-center.webp":
            media["gameplayImage"] = gp_img
            media["gameplayCaption"] = gp_cap
        if main_id == "20260910" and not media.get("rankImage"):
            media["rankImage"] = "/game-assets/events/2026-12-10_kite-lucky-chess/gameplay-monopoly-rank-ref.webp"
        payload["media"] = media

        rules = payload.get("rules") or []
        for er in extra_rules:
            prefix = er.split("】")[0]
            if not any(r.startswith(prefix) for r in rules):
                rules.append(er)
        payload["rules"] = rules
        cur.execute("UPDATE EventSchedule SET payloadJson=? WHERE mainId=?", (json.dumps(payload, ensure_ascii=False), main_id))


def sync_to_db(dec: TableDecoder, items: List[dict], db_path: Path, dry_run: bool = False):
    if not dry_run:
        backup_dir = db_path.parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now(TZ_BJT).strftime("%Y%m%d-%H%M%S")
        backup_path = backup_dir / f"before-sync-v2-{stamp}.db"
        shutil.copy2(db_path, backup_path)
        print(f"[Backup] {backup_path}")

    con = sqlite3.connect(str(db_path))
    cur = con.cursor()
    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    # 1. Load EventSchedule intervals
    events = cur.execute(
        "SELECT mainId, title, startDate, endDate, payloadJson FROM EventSchedule ORDER BY startDate"
    ).fetchall()

    # Reset subItems for target 5.4.1 theme events (20260904..20260913) cleanly before placing single-date items,
    # removing any multi-day items that belong at top-level StandaloneScheduleItem.
    event_payloads: Dict[str, dict] = {}
    for mid, title, sd, ed, pjson in events:
        p = json.loads(pjson)
        if mid in ("20260904", "20260907", "20260910", "20260913"):
            p["subItems"] = []
        event_payloads[mid] = {
            "title": title,
            "startDate": sd,
            "endDate": ed,
            "payload": p,
        }

    # Remove previously synced standalone drafts AND legacy single-date duplicates that are now folded into subItems
    if not dry_run:
        cur.execute("DELETE FROM StandaloneScheduleItem WHERE isPublished = 0")
        cur.execute(
            "DELETE FROM StandaloneScheduleItem WHERE id IN ('st-20261128-collection-7294', 'st-20261204-xeno-pet-form', 'st-20261210-surpass-6001', 'st-20261216-collection-7295')"
        )

    standalone_kept = []
    folded_subitems = []

    for it in items:
        is_single_day = it["endDate"] is None
        matched_event: Optional[str] = None
        if is_single_day:
            for mid, info in event_payloads.items():
                if info["startDate"] <= it["startDate"] <= info["endDate"]:
                    matched_event = mid
                    break

        if matched_event:
            sub_entry = {
                "id": it["id"],
                "title": it["title"],
                "icon": it["icon"],
                "desc": "\n".join(it["bullets"]),
                "startDate": it["startDate"],
                "endDate": None,
                "placement": "card",
            }
            event_payloads[matched_event]["payload"].setdefault("subItems", []).append(sub_entry)
            folded_subitems.append((matched_event, event_payloads[matched_event]["title"], it["id"], it["title"], len(it["bullets"])))
        else:
            standalone_kept.append(it)

    if not dry_run:
        # Update EventSchedule subItems
        for mid, info in event_payloads.items():
            if mid in ("20260904", "20260907", "20260910", "20260913"):
                cur.execute(
                    "UPDATE EventSchedule SET payloadJson=?, updatedAt=? WHERE mainId=?",
                    (json.dumps(info["payload"], ensure_ascii=False), now_iso, mid),
                )
        enrich_theme_combo_and_media(dec, cur)

        # Build / refresh immutable syncedSnapshot inside EventSchedule.payloadJson
        # For newly synced 5.4.1 events, capture full current payload snapshot; for earlier events, backfill if missing.
        all_ev_rows = cur.execute(
            """
            SELECT mainId, slug, title, startDate, endDate, redeemDate, hasExtraRedeemDay,
                   category, categoryLabel, gameplayLabel, linkedTool, oneLineTip, hasRank, payloadJson
            FROM EventSchedule
            """
        ).fetchall()
        for (
            mid, slug, title, sd, ed, rdate, has_extra_redeem,
            cat, cat_label, gp_label, linked_tool, one_line_tip, has_rank, pjson
        ) in all_ev_rows:
            payload = json.loads(pjson)
            if mid in ("20260904", "20260907", "20260910", "20260913") or not payload.get("syncedSnapshot"):
                payload_without_snap = {k: v for k, v in payload.items() if k != "syncedSnapshot"}
                payload["syncedSnapshot"] = {
                    "mainId": mid,
                    "slug": slug,
                    "title": title,
                    "startDate": sd,
                    "endDate": ed,
                    "redeemDate": rdate,
                    "hasExtraRedeemDay": bool(has_extra_redeem),
                    "category": cat,
                    "categoryLabel": cat_label,
                    "gameplayLabel": gp_label or "",
                    "linkedTool": linked_tool or "",
                    "oneLineTip": one_line_tip or "",
                    "hasRank": bool(has_rank),
                    **payload_without_snap,
                    "syncedAt": now_iso,
                }
                cur.execute(
                    "UPDATE EventSchedule SET payloadJson=? WHERE mainId=?",
                    (json.dumps(payload, ensure_ascii=False), mid),
                )

        # Upsert StandaloneScheduleItem drafts (isPublished = 0, never overwrite user edits on isPublished = 1,
        # while always recording/refreshing immutable syncedSnapshot).
        for it in standalone_kept:
            snap = {
                "id": it["id"],
                "title": it["title"],
                "icon": it["icon"],
                "startDate": it["startDate"],
                "endDate": it["endDate"],
                "categoryLabel": it["categoryLabel"],
                "highlights": it["highlights"],
                "detailBullets": it["bullets"],
                "syncedAt": now_iso,
            }
            existing = cur.execute(
                "SELECT isPublished, payloadJson FROM StandaloneScheduleItem WHERE id=?",
                (it["id"],),
            ).fetchone()
            if existing and existing[0] == 1:
                old_p = json.loads(existing[1] or "{}")
                old_p["syncedSnapshot"] = snap
                cur.execute(
                    "UPDATE StandaloneScheduleItem SET payloadJson=? WHERE id=?",
                    (json.dumps(old_p, ensure_ascii=False), it["id"]),
                )
                print(f"[SKIP published editable fields, updated syncedSnapshot] {it['id']}")
                continue
            pjson = json.dumps(
                {
                    "highlights": it["highlights"],
                    "detailBullets": it["bullets"],
                    "syncedSnapshot": snap,
                },
                ensure_ascii=False,
            )
            cur.execute(
                """
                INSERT INTO StandaloneScheduleItem
                (id, title, icon, startDate, endDate, categoryLabel, payloadJson, isPublished, createdAt, updatedAt)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  title=excluded.title, icon=excluded.icon, startDate=excluded.startDate,
                  endDate=excluded.endDate, categoryLabel=excluded.categoryLabel,
                  payloadJson=excluded.payloadJson, isPublished=0, updatedAt=excluded.updatedAt
                """,
                (it["id"], it["title"], it["icon"], it["startDate"], it["endDate"], it["categoryLabel"], pjson, now_iso, now_iso),
            )

        con.commit()
    con.close()

    print("=== Folded Single-Date Items (under EventSchedule.subItems) ===")
    for mid, mtitle, sid, stitle, nb in folded_subitems:
        print(f"  [{mid} {mtitle}] <- {sid} | {stitle} ({nb} lines in desc)")

    print("\n=== Top-Level StandaloneScheduleItem Drafts (isPublished=0) ===")
    for it in standalone_kept:
        print(f"  {it['id']} | {it['title']} ({it['startDate']} ~ {it['endDate'] or '待热更'}) | {len(it['bullets'])} bullets")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tables-dir", default="/home/guagua/workspace/project/danke/danke-resource/extracted_5.4.1/tables")
    ap.add_argument("--db-path", default="/home/guagua/workspace/project/danke/danke-core/data/content.db")
    ap.add_argument("--start-date", default="2026-11-27")
    ap.add_argument("--end-date", default="2026-12-31")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    dec = TableDecoder(Path(args.tables_dir))
    items = extract_all_items(dec, args.start_date, args.end_date)
    sync_to_db(dec, items, Path(args.db_path), dry_run=args.dry_run)


if __name__ == "__main__":
    main()
