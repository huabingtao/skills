#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
generate_reminder.py - 每日玩法待办与倒计时日历文章自动生成工具
专为《弹壳特攻队》自媒体打造，100%严格依据后台/数据中心返回的实际规则与备注生成极简清单。
输出路径规范: project/danke-creator/my-articles-md/提醒/YY.M.D/YY.M.D.md
"""

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path


def find_workspace_root() -> Path:
    """自动向上查找工作区根目录"""
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (
            (parent / "project" / "danke" / "danke-creator").is_dir()
            or (parent / "content" / "danke-creator").is_dir()
            or (parent / "project" / "danke-creator").is_dir()
        ):
            return parent
    cwd = Path.cwd()
    if (
        (cwd / "project" / "danke" / "danke-creator").is_dir()
        or (cwd / "content" / "danke-creator").is_dir()
        or (cwd / "project" / "danke-creator").is_dir()
    ):
        return cwd
    if env_root := os.environ.get("WORKSPACE_ROOT"):
        if Path(env_root).is_dir():
            return Path(env_root)
    return cwd



def to_short_date_str(date_obj: datetime.date) -> str:
    """将日期转换为短格式字符串，例如 2026-09-07 -> 26.9.7"""
    yy = date_obj.year % 100
    m = date_obj.month
    d = date_obj.day
    return f"{yy}.{m}.{d}"


def clean_status_text(status_text: str, name: str) -> str:
    """去除状态文案中冗余的【玩法名称】，避免前缀已有名称时重复显得呆板"""
    if not status_text:
        return ""
    cleaned = status_text.replace(f"【{name}】", "").replace(f"[{name}]", "").replace(f"本轮{name}", "本轮")
    # 清理多余空格与遗留冒号
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    cleaned = cleaned.lstrip("：: ")
    return cleaned


def fetch_daily_digest(target_date: str, api_base: str = "https://core.guaguayun.top") -> dict:
    """只接受 danke-core 规则引擎的结果；服务失败时停止生成。"""
    url = f"{api_base.rstrip('/')}/reminders/daily-digest?date={target_date}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; danke-calendar-skill/2.0)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            data = json.loads(response.read().decode("utf-8"))
        return validate_digest(data, target_date)
    except Exception as exc:
        raise RuntimeError(f"规则服务不可用或返回无效数据 ({url})；请检查服务状态或用 --digest-file 传入结果。") from exc


def download_rule_icons(items: list[dict], icons_dir: Path, assets_base: str = "https://assets.guaguayun.top") -> dict[str, str]:
    """下载每条规则的 icon 到 dist/icons/，返回 {item_id_or_name: filename} 映射"""
    icons_dir.mkdir(parents=True, exist_ok=True)
    icon_map: dict[str, str] = {}
    base = assets_base.rstrip("/")
    for item in items:
        icon_path = item.get("icon")
        if not icon_path or not isinstance(icon_path, str):
            continue
        fname = os.path.basename(icon_path.split("?")[0])
        if not fname:
            continue
        dest = icons_dir / fname
        if not dest.exists() or dest.stat().st_size == 0:
            url = icon_path if icon_path.startswith(("http://", "https://")) else f"{base}/{icon_path.lstrip('/')}"
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0 (compatible; danke-calendar-skill/2.0)"},
            )
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    dest.write_bytes(resp.read())
            except Exception:
                # 回退 curl 以兼容特定 TLS/CDN 环境
                subprocess.run(["curl", "-fsSL", url, "-o", str(dest)], check=True)
        key = item.get("id") or item.get("name", "")
        if key:
            icon_map[key] = fname
    return icon_map


def validate_digest(data: dict, target_date: str) -> dict:
    if not isinstance(data, dict) or data.get("date") != target_date:
        raise ValueError("规则结果日期必须与 --date 一致")
    if not isinstance(data.get("items"), list):
        raise ValueError("规则结果必须包含 items 数组")
    for item in data["items"]:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not isinstance(item.get("statusText"), str):
            raise ValueError("规则项目必须包含名称和状态文案")
    return data


RECOMMENDED_ARTICLES_POOL = [
    {
        "title": "【载具攻略】载具零件怎么摆？四种摆法与分配顺序参考",
        "url": "https://mp.weixin.qq.com/s/Y2qGmNvrl6uhn8TE53dG-g",
    },
    {
        "title": "【特工攻略】弹壳特攻队从入门到入土特工篇",
        "url": "https://mp.weixin.qq.com/s/5Ar4FIsI0YvgqDk46-fHyw",
    },
    {
        "title": "【载具攻略】从入门到入土载具篇",
        "url": "https://mp.weixin.qq.com/s/U4MdV7UYFi4unPy6PawVog",
    },
    {
        "title": "【宠物攻略】S宠物培养全指南——从入门到入土",
        "url": "https://mp.weixin.qq.com/s/pJitLL_Vu7wI9ctzSM-EMg",
    },
    {
        "title": "弹壳特攻队高频问答第一弹",
        "url": "https://mp.weixin.qq.com/s/QMfvpK7okI0yFyg2kRYkXQ",
    },
    {
        "title": "手把手教会你用弹壳伤害计算器",
        "url": "https://mp.weixin.qq.com/s/vN79nJW3Cyn9sy0UDGvKaw",
    },
    {
        "title": "SS神装打造优先级——合成顺序深度解析",
        "url": "https://mp.weixin.qq.com/s/DvQ9EJ7Yu4lVLtPLhkqPeg",
    },
    {
        "title": "【高频问答第二弹】《弹壳特攻队》",
        "url": "https://mp.weixin.qq.com/s/LFca8kzXxbcglBcQP19hoA",
    },
]

HIGHLIGHTED_REMINDER_NAMES = {"逃离行动", "区域行动", "联机挑战"}


def load_recommendations_pool() -> list[dict]:
    """优先加载 recommendations_pool.json，若不可用则回退至内置完整 8 篇池"""
    candidates = [
        Path(__file__).resolve().parents[2] / "danke-strategy-skill/packs/danke/config/recommendations_pool.json",
        Path.cwd() / ".agents/skills/danke-strategy-skill/packs/danke/config/recommendations_pool.json",
        Path("/Users/hbt/skills/skills/danke-strategy-skill/packs/danke/config/recommendations_pool.json"),
    ]
    for c in candidates:
        if c.exists():
            try:
                with open(c, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list) and len(data) >= 3:
                        return data
            except Exception:
                pass
    return RECOMMENDED_ARTICLES_POOL.copy()


def highlight_urgent_status(status_text: str, days_remaining: int, is_redeem_day: bool = False) -> str:
    """把倒计时 3 天内的天数/兑换日标记为醒目的红色"""
    if is_redeem_day:
        return f'<font color="#dc2626">{status_text}</font>'
    
    if days_remaining <= 3:
        # Match "还剩 X 天" or "剩 X 天" and insert clean spacing
        highlighted = re.sub(
            r'(还剩\s*\d+\s*天|剩\s*\d+\s*天)',
            r' <font color="#dc2626">\1</font>',
            status_text
        )
        highlighted = re.sub(r'\s+', ' ', highlighted).strip()
        return highlighted
    
    return status_text


def get_time_greeting(dt: datetime.datetime = None) -> str:
    """根据生成时刻动态返回问候语：早上好 / 中午好 / 下午好 / 晚上好"""
    if dt is None:
        dt = datetime.datetime.now()
    hour = dt.hour
    if 5 <= hour < 12:
        return "早上好"
    elif 12 <= hour < 14:
        return "中午好"
    elif 14 <= hour < 18:
        return "下午好"
    else:
        return "晚上好"


def build_reminder_article(
    data: dict,
    icon_map: dict[str, str] | None = None,
    cover_path: str = "./dist/cover_calendar_series.png",
) -> str:
    """严格基于后台数据组装极简日历清单 Markdown 文章，往期推荐使用 Frontmatter recommendations 元数据"""
    import random
    date_str = data.get("date", datetime.date.today().strftime("%Y-%m-%d"))
    dt = datetime.datetime.strptime(date_str, "%Y-%m-%d").date()
    yy = dt.year % 100
    month = dt.month
    day = dt.day

    items = data.get("items") or data.get("reminders") or []
    # 按照结束时间/剩余天数从小到大排序
    items = sorted(items, key=lambda x: (x.get("daysRemaining", 9999), x.get("name", "")))
    count = len(items)

    # 随机挑选 3 篇推荐文章（使用目标日期作为随机种子以保证同一天生成的幂等性）
    random.seed(int(dt.strftime("%Y%m%d")))
    pool = load_recommendations_pool()
    selected_articles = random.sample(pool, min(3, len(pool)))

    greeting = get_time_greeting()

    lines = []
    lines.append("---")
    lines.append(f'title: "【弹壳日历】{yy}年{month}月{day}日"')
    lines.append(f'social_title: "{yy}年{month}月{day}日弹壳日历"')
    lines.append(f'summary: "{yy}年{month}月{day}日《弹壳特攻队》全量{count}大玩法待办与倒计时清单汇总。"')
    lines.append("tags:")
    lines.append("  - 弹壳特攻队")
    lines.append("  - 游戏攻略")
    lines.append("  - 弹壳日历")
    lines.append("  - 每日待办")
    lines.append(f'cover: "{cover_path}"')
    lines.append('cover_vertical: "./dist/cover_vertical.png"')
    lines.append('author: "弹壳呱呱"')
    lines.append(f"date: {date_str}")
    lines.append(f"lastmod: {date_str}")
    lines.append("list_bullet: false")
    lines.append('qrcode_image: "img://弹壳呱呱微信公众号二维码"')
    lines.append("recommendations:")
    for article in selected_articles:
        lines.append(f'  - title: "{article["title"]}"')
        lines.append(f'    url: "{article.get("url", "")}"')
    lines.append("---")
    lines.append("")
    lines.append("![article-top](img://article-top){type=banner}")
    lines.append("")
    lines.append(f"# {yy} 年 {month} 月 {day} 日弹壳日历")
    lines.append("")
    lines.append(f"各位特工大家{greeting}，我是呱呱！")
    lines.append("")
    lines.append(f"今天（{yy} 年 {month} 月 {day} 日）游戏内各玩法的最新待办与事项提醒如下：")
    lines.append("")

    for item in items:
        name = item.get("name", "")
        raw_status_text = item.get("statusText", "")
        days_remaining = item.get("daysRemaining", 9999)
        is_redeem_day = item.get("isRedeemDay", False)
        
        status_text = clean_status_text(raw_status_text, name)
        status_text = highlight_urgent_status(status_text, days_remaining, is_redeem_day)
        note = item.get("digestNote")
        display_name = (
            f'<font color="#dc2626">{name}</font>'
            if name in HIGHLIGHTED_REMINDER_NAMES
            else name
        )
        icon_prefix = ""
        if icon_map:
            key = item.get("id") or name
            icon_fname = icon_map.get(key)
            if icon_fname:
                icon_prefix = f"![{name}](./dist/icons/{icon_fname}){{type=icon}}"

        # 单行展示：自然无序列表 + 规则图标 + 玩法名称 + 状态文案（备注）
        if note and note.strip():
            lines.append(f"- {icon_prefix}{display_name}：{status_text}（{note.strip()}）")
        else:
            lines.append(f"- {icon_prefix}{display_name}：{status_text}")

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("攻略创作不易，如果帮到了你，请大家多多**转发、点赞和关注**！你们的支持是呱呱持续输出干货的最大动力！")
    lines.append("")
    lines.append("【免责声明】本攻略纯属个人**经验分享**，**仅供参考**，不构成任何消费建议。游戏版本更新较快，具体数值以游戏内实际表现为准。本攻略所引用的美术图片及游戏内截图版权均归 Habby 公司所有。")
    lines.append("")

    return "\n".join(lines)


def auto_tag_file(file_path: Path):
    """自动调用 auto_tag.py 进行专有名词宏标签标注"""
    ws = find_workspace_root()
    skill_roots = [
        ws / ".agents" / "skills" / "danke-strategy-skill",
        ws / "skills" / "skills" / "danke-strategy-skill",
        ws / "skills" / "danke-strategy-skill",
        ws / "skill" / "danke-strategy-skill",
        Path.home() / "skills" / "skills" / "danke-strategy-skill",
    ]
    auto_tag_script = None
    mapping_file = None
    for root in skill_roots:
        s = root / "scripts" / "auto_tag.py"
        if s.exists():
            auto_tag_script = s
            m = root / "packs" / "danke" / "image_mapping.json"
            if m.exists():
                mapping_file = m
            break
    if auto_tag_script:
        try:
            cmd = [sys.executable, str(auto_tag_script)]
            if mapping_file:
                cmd.extend(["-m", str(mapping_file)])
            cmd.extend(["-i", str(file_path)])
            subprocess.run(cmd, check=True)
            print("✔ 专有名词宏自动标注完成")
        except Exception as e:
            print(f"⚠️ 自动宏标注跳过: {e}")


def copy_series_cover(creator_root: Path, dist_dir: Path) -> Path | None:
    """将共同系列封面复制到当天文章 dist/cover_calendar_series.png"""
    dist_dir.mkdir(parents=True, exist_ok=True)
    series_cover = creator_root / "my-articles-md" / "提醒" / "日历系列封面" / "dist" / "cover_calendar_series.png"
    if series_cover.exists():
        dest = dist_dir / "cover_calendar_series.png"
        shutil.copy2(series_cover, dest)
        print(f"🖼️ 已复用共同系列封面: {dest}")
        return dest
    print(f"⚠️ 未找到共同系列封面: {series_cover}")
    return None


def generate_covers(out_dir: Path, target_date_obj: datetime.date = None):
    """使用全特工专属底图与带当天日期的文案生成封面（横屏与竖屏双模）"""
    out_dir.mkdir(parents=True, exist_ok=True)
    ws = find_workspace_root()
    make_cover_script = None
    for cand in [
        ws / "skills" / "wechat-cover-generator" / "scripts" / "make_cover.py",
        ws / ".agents" / "skills" / "wechat-cover-generator" / "scripts" / "make_cover.py",
        Path.home() / "skills" / "skills" / "wechat-cover-generator" / "scripts" / "make_cover.py",
    ]:
        if cand.exists():
            make_cover_script = cand
            break

    bg_img = Path(__file__).resolve().parent.parent / "assets" / "reminder_cover_bg.jpg"
    if not bg_img.exists():
        for cand_bg in [
            ws / "skills" / "danke-calendar-skill" / "assets" / "reminder_cover_bg.jpg",
            ws / ".agents" / "skills" / "danke-calendar-skill" / "assets" / "reminder_cover_bg.jpg",
            Path.home() / "skills" / "skills" / "danke-calendar-skill" / "assets" / "reminder_cover_bg.jpg",
        ]:
            if cand_bg.exists():
                bg_img = cand_bg
                break

    if target_date_obj is None:
        target_date_obj = datetime.date.today()

    cover_text = f"弹壳特攻队\n提醒日历{target_date_obj.year}.{target_date_obj.month}.{target_date_obj.day}"

    if make_cover_script and make_cover_script.exists() and bg_img.exists():
        try:
            # 1. 横屏封面 900x384
            cmd_h = [
                sys.executable,
                str(make_cover_script),
                "-i", str(bg_img),
                "-t", cover_text,
                "-o", str(out_dir / "cover.png"),
                "--style", "horizontal",
            ]
            subprocess.run(cmd_h, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            # 2. 竖屏封面 640x853
            cmd_v = [
                sys.executable,
                str(make_cover_script),
                "-i", str(bg_img),
                "-t", cover_text,
                "-o", str(out_dir / "cover_vertical.png"),
                "--style", "vertical",
            ]
            subprocess.run(cmd_v, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            print(f"🖼️ 专属双模封面已自动生成: {out_dir / 'cover.png'}, {out_dir / 'cover_vertical.png'} (文字: {cover_text})")
        except Exception as e:
            raise RuntimeError("封面生成失败") from e
    else:
        raise FileNotFoundError(f"缺少封面脚本 ({make_cover_script}) 或背景素材 ({bg_img})")


def main():
    parser = argparse.ArgumentParser(description="自动生成《弹壳特攻队》每日玩法待办与倒计时日历文章")
    parser.add_argument("--date", help="指定生成日期 (YYYY-MM-DD)，默认为当天", default=datetime.date.today().strftime("%Y-%m-%d"))
    parser.add_argument("--api-base", help="danke-core API 地址", default=os.environ.get("DANKE_API_BASE_URL", "https://core.guaguayun.top"))
    parser.add_argument("--assets-base", help="游戏图标资源 CDN 地址", default=os.environ.get("DANKE_ASSETS_BASE_URL", "https://assets.guaguayun.top"))
    parser.add_argument("--output-dir", help="自定义输出目录")

    parser.add_argument("--digest-file", type=Path, help="MCP get_reminder_rules 或 API 返回的 JSON 文件")
    parser.add_argument("--no-icons", action="store_true", help="不下载也不嵌入每条规则的 icon")
    parser.add_argument("--generate-covers", action="store_true", help="动态生成带日期封面（默认沿用共同系列封面）")
    parser.add_argument("--skip-covers", action="store_true", help="兼容保留参数，默认即不生成动态封面")

    args = parser.parse_args()
    target_date_str = args.date
    target_date_obj = datetime.datetime.strptime(target_date_str, "%Y-%m-%d").date()

    print(f"📡 正在拉取 {target_date_str} 提醒规则数据...")
    if args.digest_file:
        digest_data = validate_digest(json.loads(args.digest_file.read_text(encoding="utf-8-sig")), target_date_str)
    else:
        digest_data = fetch_daily_digest(target_date_str, api_base=args.api_base)

    items = digest_data.get("items") or digest_data.get("reminders") or []
    total_rules = len(items)
    print(f"✅ 成功获取 {total_rules} 项生效规则（100% 严格使用后台配置文案）")

    # 确定短格式输出目录：project/danke/danke-creator/my-articles-md/提醒/YY.M.D/YY.M.D.md
    ws = find_workspace_root()
    short_date = to_short_date_str(target_date_obj)

    if (ws / "project" / "danke" / "danke-creator").is_dir():
        creator_root = ws / "project" / "danke" / "danke-creator"
    elif (ws / "content" / "danke-creator").is_dir():
        creator_root = ws / "content" / "danke-creator"
    else:
        creator_root = ws / "project" / "danke-creator"

    if args.output_dir:
        out_dir = Path(args.output_dir)
    else:
        out_dir = creator_root / "my-articles-md" / "提醒" / short_date

    dist_dir = out_dir / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    digest_out = dist_dir / "digest.json"
    if not args.digest_file or args.digest_file.resolve() != digest_out.resolve():
        digest_out.write_text(json.dumps(digest_data, ensure_ascii=False, indent=2), encoding="utf-8")

    icon_map: dict[str, str] = {}
    if not args.no_icons:
        icon_map = download_rule_icons(items, dist_dir / "icons", assets_base=args.assets_base)
        print(f"🎨 已就绪 {len(icon_map)} 个规则图标: {dist_dir / 'icons'}")

    cover_path = "./dist/cover.png" if (args.generate_covers and not args.skip_covers) else "./dist/cover_calendar_series.png"
    article_content = build_reminder_article(digest_data, icon_map=icon_map, cover_path=cover_path)

    out_file = out_dir / f"{short_date}.md"
    out_file.write_text(article_content, encoding="utf-8")
    print(f"💾 文章已写入: {out_file}")

    # 封面处理：默认沿用共同系列封面；仅显式指定 --generate-covers 时动态生成
    if args.generate_covers and not args.skip_covers:
        generate_covers(dist_dir, target_date_obj)
    else:
        copy_series_cover(creator_root, dist_dir)

    # 自动宏标注
    auto_tag_file(out_file)

    print(f"🎉 【{short_date} ({target_date_str}) 弹壳日历事项清单生成完毕】！")


if __name__ == "__main__":
    main()
