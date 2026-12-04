---
name: wechat-publisher-skill
description: 将任意微信公众号格式的 _wechat.html 文件一键发布到微信公众号草稿箱。支持自动读取旁注 .json 元数据（标题、封面、作者）、图片上传微信 CDN、MD5 去重缓存、草稿 MediaID 跟踪（避免重复创建）。触发词：发布微信草稿, 推送到公众号, 微信发布, publish wechat, 上传公众号
---

# wechat-publisher-skill

专门负责将已编译好的微信 HTML 文章发布到公众号草稿箱的通用技能包。

> **与 `danke-strategy-skill` 的关系**：`danke-strategy-skill` 负责攻略美化与 HTML 编译，`wechat-publisher-skill` 负责发布，两者通过标准 `_wechat.html` 格式对接，各自独立运行。

## 当前稿件与发布核验

- 修改前先读磁盘源码并保留用户编辑，重新编译本次最新 `_wechat.html` 与旁注 JSON。新增方案要同时核对标题、摘要、累计奖励和补钻表；不要只更新源文件就报告草稿已更新。
- 发布前处理缺失图片/宏警告，核对横版封面与元数据对应。未知图标可保留道具文字，不能上传空图。
- 默认使用现有 MediaID 更新。发布后用当前账号客户端回读 `/draft/get`，核对标题、作者、各方案奖励及关键预算、封面 thumb 和全部图片地址；微信可能把 `src` 改为 `data-src`，两者均应检查。验证记录写入该文章 `dist/`，不包含 token、secret 或 Cookie。
- 缓存命中只代表脚本选择跳过上传，不替代远端状态核验。回读失败或存在差异时说明实际状态，不反复新建草稿。
- 此处的草稿更新权限不等于公开群发权限；按用户原请求完成相应交付。

---

## 使用方法

```bash
python3 .agents/skills/wechat-publisher-skill/scripts/publish.py \
  -c <_wechat.html 路径> \
  [--account <账号名/别名/AppID>] \
  [--accounts <账号1,账号2>] \
  [--all-accounts] \
  [--cover <封面图>] \
  [--new]
```

### 多账号路由约定

- **默认账号**：未指定 `--account` 时，默认发布到 `~/.wechat_config.json` 中的 `default_account`（当前为「弹壳呱呱」订阅号）。
- **按名称/别名指定**：用户明确提到「弹壳百宝箱」或「服务号」时传 `--account 弹壳百宝箱`（或 `baibaoxiang`）；要求多个号同时发布时传 `--accounts guagua,baibaoxiang` 或 `--all-accounts`。
- **发「弹壳百宝箱」必须剔除「弹壳呱呱」内容**：当目标账号为「弹壳百宝箱」（`baibaoxiang`）时，发布阶段必须自动删除所有「弹壳呱呱」专属内容（包含顶部 `article-top` 品牌 Banner、含“呱呱”的关注引导语、`往期精彩推荐` 区块及 `弹壳呱呱` 公众号二维码区块），且不修改本地源 `_wechat.html`（由 `publish.py` 的 `sanitize_html_for_account` 在上传前自动清洗）。
- **隔离机制**：AccessToken（`.wechat_token_cache.json`）、封面与正文图片缓存（`.wechat_image_cache.json` / `~/.wechat_image_cache_global.json`）、草稿记录（`.wechat_draft_cache.json`）均按 `appid` 彻底隔离，且发布过程不破坏原始 `_wechat.html`（发布快照另存为 `.wechat_published_<account_key>.html`）。

### 常用示例

```bash
# 列出已配置账号（仅展示名称、别名与脱敏 AppID）
python3 .agents/skills/wechat-publisher-skill/scripts/publish.py --list-accounts

# 发布到默认公众号（弹壳呱呱）
python3 .agents/skills/wechat-publisher-skill/scripts/publish.py -c 活动攻略_wechat.html

# 发布到指定服务号（弹壳百宝箱）
python3 .agents/skills/wechat-publisher-skill/scripts/publish.py -c 活动攻略_wechat.html --account 弹壳百宝箱

# 同时发布到所有已配置账号
python3 .agents/skills/wechat-publisher-skill/scripts/publish.py -c 活动攻略_wechat.html --all-accounts

# 强制创建新草稿（不更新已有草稿）
python3 .agents/skills/wechat-publisher-skill/scripts/publish.py -c 活动攻略_wechat.html --new

# 测试指定或全部账号凭证与白名单是否有效
python3 .agents/skills/wechat-publisher-skill/scripts/publish.py --test-config --all-accounts
```

---

## 凭证配置

凭证读取优先级（由高到低）：

1. CLI 参数：`--appid` / `--secret`
2. 显式账号选择：`--account` / `--accounts` / `--all-accounts`（读取 `~/.wechat_config.json`）
3. 环境变量：`WECHAT_APPID` / `WECHAT_APPSECRET`（未传账号选择参数时生效）
4. `~/.wechat_config.json`（推荐，v2 多账号结构，权限 `0600`，脱离 Git 仓库）
5. `scripts/config.json`（旧版单账号兼容回退）

首次使用时运行 `--test-config` 会引导你交互式配置并保存凭证至 `~/.wechat_config.json`。

---

## 核心能力

| 功能 | 说明 |
| :--- | :--- |
| **自动元数据读取** | 自动读取 `_wechat.json` 旁注文件获取标题、封面、作者 |
| **草稿缓存优先覆盖** | 默认读取 `.wechat_draft_cache.json` 中同路径/同名记录的 MediaID 覆盖更新现有草稿，防止重复建草稿 |
| **图片 CDN 上传** | 本地/远程/base64 图片全自动上传到微信 CDN 并替换 src |
| **MD5 去重缓存** | 相同图片只上传一次，多次运行跳过已上传图片 |
| **草稿 ID 跟踪** | 记录已发布草稿的 MediaID，内容无变化时跳过重复更新 |
| **草稿更新模式** | 如草稿 MediaID 已删除，自动降级为创建新草稿；仅指定 `--new` 时新建草稿 |


---

## 依赖安装

```bash
pip install requests
```
