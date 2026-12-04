#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
wechat-publisher-skill: Universal Multi-Account WeChat Official Account Draft Publisher

Accepts any compiled _wechat.html + sidecar metadata JSON,
uploads images to WeChat CDN, and creates/updates a draft in the target account(s)' 草稿箱.

Usage:
    python3 publish.py -c <path_to_wechat.html> [--account <name/alias/appid>] [--cover <cover.png>] [--new]
    python3 publish.py -c <path_to_wechat.html> --accounts guagua,baibaoxiang
    python3 publish.py -c <path_to_wechat.html> --all-accounts
    python3 publish.py --list-accounts
    python3 publish.py --test-config [--account <name> | --all-accounts]

Credentials are read from (in order):
    1. --appid / --secret CLI args
    2. WECHAT_APPID / WECHAT_APPSECRET environment variables (when no --account/--accounts/--all-accounts given)
    3. ~/.wechat_config.json (recommended; supports v2 multi-account & legacy v1 format)
    4. scripts/config.json (legacy fallback)
"""

import os
import sys
import json
import argparse
import re
import hashlib
import tempfile
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

# Resolve wechat_api.py from the same scripts/ directory
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wechat_api import WeChatClient


@dataclass
class AccountConfig:
    key: str
    name: str
    appid: str
    appsecret: str
    aliases: List[str] = field(default_factory=list)
    account_type: str = "subscription"
    default_author: Optional[str] = None
    author_override: Optional[str] = None
    is_default: bool = False


@dataclass
class PublishResult:
    media_id: Optional[str] = None
    action: Optional[str] = None
    skipped: bool = False
    account_key: Optional[str] = None
    account_name: Optional[str] = None
    appid: Optional[str] = None
    error: Optional[str] = None


def mask_appid(appid: Optional[str]) -> str:
    if not appid:
        return ""
    if len(appid) <= 10:
        return appid[:3] + "..."
    return f"{appid[:6]}...{appid[-4:]}"


def _sanitize_key(key: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_\-]+", "_", key or "default").strip("_") or "default"


# ─────────────────────────────── Cache helpers ────────────────────────────────

def get_file_md5(file_path):
    if not os.path.exists(file_path) or not os.path.isfile(file_path):
        return None
    md5_hash = hashlib.md5()
    try:
        with open(file_path, "rb") as f:
            for byte_block in iter(lambda: f.read(4096), b""):
                md5_hash.update(byte_block)
        return md5_hash.hexdigest()
    except Exception as e:
        print(f"  ⚠ Failed to compute MD5 for {file_path}: {e}")
        return None


GLOBAL_CACHE_FILE = os.path.expanduser("~/.wechat_image_cache_global.json")


def _extract_image_bucket(raw_data, appid: Optional[str], default_appid: Optional[str]) -> Dict[str, Dict[str, str]]:
    """Extract per-appid image cache bucket, migrating legacy flat format into default_appid."""
    if not isinstance(raw_data, dict):
        return {"content_images": {}, "thumb_materials": {}}

    # v2 multi-account format
    if "accounts" in raw_data and isinstance(raw_data["accounts"], dict):
        if not appid:
            return {"content_images": {}, "thumb_materials": {}}
        bucket = raw_data["accounts"].get(appid, {})
        return {
            "content_images": dict(bucket.get("content_images", {})),
            "thumb_materials": dict(bucket.get("thumb_materials", {})),
        }

    # Legacy flat format: only expose to legacy callers (appid is None) or default_appid
    if appid is None or default_appid is None or appid == default_appid:
        return {
            "content_images": dict(raw_data.get("content_images", {})),
            "thumb_materials": dict(raw_data.get("thumb_materials", {})),
        }
    return {"content_images": {}, "thumb_materials": {}}


def _merge_and_write_image_cache(path: str, bucket: Dict[str, Dict[str, str]],
                                 appid: Optional[str], default_appid: Optional[str]) -> None:
    if not appid:
        # Legacy flat write for backward-compatible callers/tests
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(bucket, f, ensure_ascii=False, indent=2)
        return

    container = {"version": 2, "accounts": {}}
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                existing = json.load(f)
            if isinstance(existing, dict):
                if "accounts" in existing and isinstance(existing["accounts"], dict):
                    container["accounts"] = existing["accounts"]
                elif "content_images" in existing or "thumb_materials" in existing:
                    legacy_owner = default_appid or appid
                    container["accounts"][legacy_owner] = {
                        "content_images": dict(existing.get("content_images", {})),
                        "thumb_materials": dict(existing.get("thumb_materials", {})),
                    }
        except Exception:
            pass

    target = container["accounts"].setdefault(appid, {"content_images": {}, "thumb_materials": {}})
    target["content_images"].update(bucket.get("content_images", {}))
    target["thumb_materials"].update(bucket.get("thumb_materials", {}))

    with open(path, 'w', encoding='utf-8') as f:
        json.dump(container, f, ensure_ascii=False, indent=2)


def load_cache(cache_file, appid: Optional[str] = None, default_appid: Optional[str] = None):
    merged = {"content_images": {}, "thumb_materials": {}}
    # 1. Load global shared cache (isolated by appid)
    if os.path.exists(GLOBAL_CACHE_FILE):
        try:
            with open(GLOBAL_CACHE_FILE, 'r', encoding='utf-8') as f:
                g_data = json.load(f)
                g_bucket = _extract_image_bucket(g_data, appid, default_appid)
                merged["content_images"].update(g_bucket["content_images"])
                merged["thumb_materials"].update(g_bucket["thumb_materials"])
        except Exception:
            pass

    # 2. Overlay local directory cache (isolated by appid)
    if os.path.exists(cache_file):
        try:
            with open(cache_file, 'r', encoding='utf-8') as f:
                l_data = json.load(f)
                l_bucket = _extract_image_bucket(l_data, appid, default_appid)
                merged["content_images"].update(l_bucket["content_images"])
                merged["thumb_materials"].update(l_bucket["thumb_materials"])
        except Exception:
            pass

    return merged


def save_cache(cache, cache_file, appid: Optional[str] = None, default_appid: Optional[str] = None):
    # Save to local directory
    try:
        _merge_and_write_image_cache(cache_file, cache, appid, default_appid)
    except Exception as e:
        print(f"  ⚠ Failed to save local cache: {e}")

    # Save to global shared cache
    try:
        _merge_and_write_image_cache(GLOBAL_CACHE_FILE, cache, appid, default_appid)
    except Exception as e:
        print(f"  ⚠ Failed to save global cache: {e}")


def load_draft_cache(draft_cache_file, appid: Optional[str] = None, default_appid: Optional[str] = None):
    if not os.path.exists(draft_cache_file):
        return {}
    try:
        with open(draft_cache_file, 'r', encoding='utf-8') as f:
            raw = json.load(f)
    except Exception:
        return {}

    if not isinstance(raw, dict):
        return {}

    # v2 multi-account format
    if "accounts" in raw and isinstance(raw["accounts"], dict):
        if not appid:
            return {}
        return dict(raw["accounts"].get(appid, {}))

    # Legacy flat format: only expose to legacy callers or default_appid
    if appid is None or default_appid is None or appid == default_appid:
        return dict(raw)
    return {}


def save_draft_cache(cache, draft_cache_file, appid: Optional[str] = None, default_appid: Optional[str] = None):
    try:
        if not appid:
            with open(draft_cache_file, 'w', encoding='utf-8') as f:
                json.dump(cache, f, ensure_ascii=False, indent=2)
            return

        container = {"version": 2, "accounts": {}}
        if os.path.exists(draft_cache_file):
            try:
                with open(draft_cache_file, 'r', encoding='utf-8') as f:
                    existing = json.load(f)
                if isinstance(existing, dict):
                    if "accounts" in existing and isinstance(existing["accounts"], dict):
                        container["accounts"] = existing["accounts"]
                    elif existing:
                        legacy_owner = default_appid or appid
                        container["accounts"][legacy_owner] = existing
            except Exception:
                pass

        container["accounts"][appid] = cache
        with open(draft_cache_file, 'w', encoding='utf-8') as f:
            json.dump(container, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"  ⚠ Failed to save draft cache: {e}")


# ─────────────────────────────── Image processing ────────────────────────────

def process_content_images(client, html_content, base_dir, cache, cache_file,
                           appid: Optional[str] = None, default_appid: Optional[str] = None):
    """
    Finds all <img> tags, uploads local/remote images to WeChat CDN,
    and replaces src attributes. Uses MD5 caching (isolated by appid) to skip duplicate uploads.
    """
    img_pattern = r'<img([^>]*?)src=["\']([^"\']+)["\']([^>]*?)>'

    def replacer(match):
        prefix = match.group(1)
        src = match.group(2)
        suffix = match.group(3)

        if "mmbiz.qpic.cn" in src:
            return match.group(0)

        temp_file = None
        try:
            if src.startswith('data:image/'):
                header, base64_data = src.split(',', 1)
                ext = '.png'
                if 'image/jpeg' in header or 'image/jpg' in header:
                    ext = '.jpg'
                elif 'image/gif' in header:
                    ext = '.gif'
                elif 'image/webp' in header:
                    ext = '.webp'
                import base64
                img_bytes = base64.b64decode(base64_data)
                fd, temp_path = tempfile.mkstemp(suffix=ext)
                with os.fdopen(fd, 'wb') as tmp:
                    tmp.write(img_bytes)
                temp_file = temp_path
                upload_path = temp_path

            elif src.startswith(('http://', 'https://')):
                print(f"  → Downloading remote image: {src[:60]}...")
                response = requests.get(src, timeout=10)
                if response.status_code == 200:
                    ext = os.path.splitext(src.split('?')[0])[1] or '.jpg'
                    fd, temp_path = tempfile.mkstemp(suffix=ext)
                    with os.fdopen(fd, 'wb') as tmp:
                        tmp.write(response.content)
                    temp_file = temp_path
                    upload_path = temp_path
                else:
                    print(f"  ⚠ Failed to download image: {src}")
                    return match.group(0)
            else:
                clean_src = urllib.parse.unquote(src)
                potential_paths = [
                    os.path.join(base_dir, clean_src),
                    os.path.join(base_dir, clean_src.lstrip('/')),
                    os.path.join(base_dir, '..', clean_src),
                    os.path.join(base_dir, '..', '..', clean_src),
                    os.path.join(os.path.dirname(base_dir), clean_src.lstrip('/')),
                    clean_src
                ]
                if 'danke-strategy-skill' in clean_src:
                    idx = clean_src.find('danke-strategy-skill')
                    rel_sub = clean_src[idx:]
                    for s_dir in [
                        Path(__file__).resolve().parents[2],
                        Path(__file__).resolve().parents[1].parent,
                        Path.home() / ".agents" / "skills",
                        Path.home() / ".gemini" / "config" / "skills",
                        Path.cwd() / "skills",
                        Path.cwd() / ".agents" / "skills",
                    ]:
                        potential_paths.append(str(s_dir / rel_sub))

                upload_path = None
                for path in potential_paths:
                    norm = os.path.abspath(path)
                    if os.path.exists(norm) and os.path.isfile(norm):
                        upload_path = norm
                        break

                if not upload_path:
                    norm_src = clean_src.replace('\\', '/')
                    img_name = os.path.basename(clean_src)
                    search_roots = [
                        base_dir,
                        os.path.abspath(os.path.join(base_dir, '..')),
                    ]
                    for anchor in [Path(__file__).resolve(), Path.cwd()]:
                        for parent in [anchor, *anchor.parents]:
                            cand_assets = parent / "project" / "danke" / "danke-assets" / "public"
                            if cand_assets.is_dir():
                                search_roots.append(str(cand_assets))
                                break
                    for s_root in search_roots:
                        if not os.path.isdir(s_root):
                            continue
                        for r, d, files in os.walk(s_root):
                            d[:] = [dn for dn in d if dn not in ('venv', '.venv', '.git', '__pycache__', 'node_modules')]
                            if img_name in files:
                                upload_path = os.path.join(r, img_name)
                                break
                            for f in files:
                                full_f = os.path.join(r, f).replace('\\', '/')
                                if full_f.endswith(norm_src):
                                    upload_path = os.path.join(r, f)
                                    break
                            if upload_path:
                                break
                        if upload_path:
                            break

                if not upload_path:
                    print(f"  ⚠ Local image not found: {src}")
                    return match.group(0)

            md5_val = get_file_md5(upload_path)
            if md5_val and md5_val in cache["content_images"]:
                wechat_url = cache["content_images"][md5_val]
                print(f"  ⚡ Cache hit for {os.path.basename(upload_path)}: {wechat_url[:50]}...")
                return f'<img{prefix}src="{wechat_url}"{suffix}>'

            print(f"  → Uploading to WeChat CDN: {os.path.basename(upload_path)}...")
            wechat_url = client.upload_content_image(upload_path)
            print(f"  ✅ Uploaded. URL: {wechat_url[:50]}...")

            if md5_val:
                cache["content_images"][md5_val] = wechat_url
                save_cache(cache, cache_file, appid=appid, default_appid=default_appid)

            return f'<img{prefix}src="{wechat_url}"{suffix}>'

        except Exception as e:
            print(f"  ⚠ Error processing image {src}: {e}")
            return match.group(0)
        finally:
            if temp_file and os.path.exists(temp_file):
                os.remove(temp_file)

    return re.sub(img_pattern, replacer, html_content)


# ─────────────────────────────── Config & credentials ────────────────────────

def load_config():
    """Load credentials from standard config locations (~/.wechat_config.json first)."""
    config_paths = [
        os.path.expanduser('~/.wechat_config.json'),
        'config.json',
        'scripts/config.json',
        os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config.json'),
    ]
    for path in config_paths:
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return data
            except Exception as e:
                print(f"⚠ Warning: Failed to parse config file '{path}': {e}")
    return {}


def parse_accounts_from_config(config: dict) -> Tuple[List[AccountConfig], Optional[str]]:
    """Parse v2 multi-account or legacy v1 single-account config into AccountConfig list."""
    if not isinstance(config, dict):
        return [], None

    accounts: List[AccountConfig] = []
    if "accounts" in config and isinstance(config["accounts"], dict):
        default_key = config.get("default_account")
        for key, item in config["accounts"].items():
            if not isinstance(item, dict):
                continue
            appid = (item.get("appid") or "").strip()
            appsecret = (item.get("appsecret") or "").strip()
            if not appid or not appsecret:
                continue
            aliases = list(item.get("aliases") or [])
            accounts.append(AccountConfig(
                key=key,
                name=item.get("name") or key,
                appid=appid,
                appsecret=appsecret,
                aliases=aliases,
                account_type=item.get("type") or "subscription",
                default_author=item.get("default_author"),
                author_override=item.get("author_override"),
                is_default=(key == default_key),
            ))
        if accounts and not any(a.is_default for a in accounts):
            accounts[0].is_default = True
            default_key = accounts[0].key
        return accounts, default_key

    # Legacy v1 single-account config
    appid = (config.get("appid") or "").strip()
    appsecret = (config.get("appsecret") or "").strip()
    if appid and appsecret:
        accounts.append(AccountConfig(
            key="default",
            name=config.get("name") or "default",
            appid=appid,
            appsecret=appsecret,
            aliases=["default"],
            default_author=config.get("default_author"),
            author_override=config.get("author_override"),
            is_default=True,
        ))
        return accounts, "default"

    return [], None


def _match_account(query: str, accounts: List[AccountConfig]) -> Optional[AccountConfig]:
    q = (query or "").strip().lower()
    if not q:
        return None
    for acc in accounts:
        candidates = [acc.key, acc.name, acc.appid, *acc.aliases]
        if any(str(c).strip().lower() == q for c in candidates if c):
            return acc
    return None


def _format_available_accounts(accounts: List[AccountConfig]) -> str:
    if not accounts:
        return "(none configured)"
    parts = []
    for a in accounts:
        alias_str = f" / aliases: {', '.join(a.aliases)}" if a.aliases else ""
        parts.append(f"{a.key} ({a.name}, {mask_appid(a.appid)}{alias_str})")
    return "; ".join(parts)


def resolve_target_accounts(
    config: dict,
    account: Optional[str] = None,
    accounts_csv: Optional[str] = None,
    all_accounts: bool = False,
    cli_appid: Optional[str] = None,
    cli_secret: Optional[str] = None,
) -> Tuple[List[AccountConfig], Optional[str]]:
    """
    Resolve target AccountConfig list and default_appid.
    Priority: CLI --appid/--secret > explicit --account/--accounts/--all-accounts > ENV > default_account.
    """
    configured, default_key = parse_accounts_from_config(config)
    default_acc = next((a for a in configured if a.is_default), configured[0] if configured else None)
    default_appid = default_acc.appid if default_acc else None

    # 1. Explicit CLI --appid + --secret
    if cli_appid or cli_secret:
        env_appid = os.environ.get('WECHAT_APPID')
        env_secret = os.environ.get('WECHAT_APPSECRET')
        appid = cli_appid or env_appid or (default_acc.appid if default_acc else None)
        secret = cli_secret or env_secret or (default_acc.appsecret if default_acc else None)
        if not appid or not secret:
            raise ValueError("Both --appid and --secret are required when overriding credentials via CLI.")
        matched = _match_account(appid, configured)
        if matched:
            return [AccountConfig(
                key=matched.key, name=matched.name, appid=appid, appsecret=secret,
                aliases=matched.aliases, account_type=matched.account_type,
                default_author=matched.default_author, author_override=matched.author_override,
                is_default=matched.is_default,
            )], default_appid or appid
        return [AccountConfig(key="cli", name=mask_appid(appid), appid=appid, appsecret=secret)], default_appid or appid

    # 2. Explicit account selection flags
    if all_accounts:
        if not configured:
            raise ValueError("No accounts configured in ~/.wechat_config.json.")
        return list(configured), default_appid

    if accounts_csv:
        queries = [q.strip() for q in accounts_csv.split(",") if q.strip()]
        if not queries:
            raise ValueError("--accounts cannot be empty.")
        selected: List[AccountConfig] = []
        seen_appids = set()
        for q in queries:
            matched = _match_account(q, configured)
            if not matched:
                raise ValueError(f"Unknown WeChat account '{q}'. Available: {_format_available_accounts(configured)}")
            if matched.appid not in seen_appids:
                selected.append(matched)
                seen_appids.add(matched.appid)
        return selected, default_appid

    if account:
        matched = _match_account(account, configured)
        if not matched:
            raise ValueError(f"Unknown WeChat account '{account}'. Available: {_format_available_accounts(configured)}")
        return [matched], default_appid

    # 3. Environment variables (when no explicit account flag was given)
    env_appid = (os.environ.get('WECHAT_APPID') or "").strip()
    env_secret = (os.environ.get('WECHAT_APPSECRET') or "").strip()
    if env_appid and env_secret:
        matched = _match_account(env_appid, configured)
        if matched:
            return [AccountConfig(
                key=matched.key, name=matched.name, appid=env_appid, appsecret=env_secret,
                aliases=matched.aliases, account_type=matched.account_type,
                default_author=matched.default_author, author_override=matched.author_override,
                is_default=matched.is_default,
            )], default_appid or env_appid
        return [AccountConfig(key="env", name=mask_appid(env_appid), appid=env_appid, appsecret=env_secret)], default_appid or env_appid

    # 4. Default configured account
    if default_acc:
        return [default_acc], default_appid

    return [], None


def print_accounts_list(config: dict) -> None:
    accounts, _ = parse_accounts_from_config(config)
    if not accounts:
        print("No WeChat accounts configured. Run with --test-config to set up.")
        return
    print("\nConfigured WeChat Accounts:")
    print("-" * 78)
    print(f"{'KEY':<14} {'NAME':<14} {'TYPE':<14} {'APPID':<18} {'DEFAULT'}")
    print("-" * 78)
    for a in accounts:
        default_mark = "★ default" if a.is_default else ""
        print(f"{a.key:<14} {a.name:<14} {a.account_type:<14} {mask_appid(a.appid):<18} {default_mark}")
        if a.aliases:
            print(f"               aliases: {', '.join(a.aliases)}")
    print("-" * 78)


def setup_interactive_config():
    """Interactively prompt for credentials and optionally save them to ~/.wechat_config.json."""
    print("\n" + "!"*60)
    print("🛠️  WECHAT OFFICIAL ACCOUNT SETUP")
    print("!"*60)
    print("You need credentials from the WeChat Admin Platform.")
    print("\n🚨 CRITICAL: Add your server IP to the 'IP Whitelist' in WeChat Admin!")
    print("!"*60 + "\n")

    appid = input("Enter your WeChat AppID: ").strip()
    appsecret = input("Enter your WeChat AppSecret: ").strip()

    if not appid or not appsecret:
        return None, None

    save = input("\nSave to ~/.wechat_config.json for future use? (y/n): ")
    if save.lower() == 'y':
        try:
            config_path = os.path.expanduser('~/.wechat_config.json')
            data = {
                "version": 2,
                "default_account": "default",
                "accounts": {
                    "default": {
                        "name": "default",
                        "aliases": ["default"],
                        "type": "subscription",
                        "appid": appid,
                        "appsecret": appsecret,
                    }
                }
            }
            with open(config_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.chmod(config_path, 0o600)
            print(f"✅ Credentials saved to: {config_path} (mode 600)")
        except Exception as e:
            print(f"⚠ Warning: Could not save config file: {e}")

    return appid, appsecret


# ─────────────────────────────── Core publish function ───────────────────────

def load_content_metadata(content_path):
    """Loads sidecar metadata JSON for a compiled HTML file."""
    metadata = {}
    meta_path = os.path.splitext(content_path)[0] + ".json"
    if os.path.exists(meta_path):
        try:
            with open(meta_path, 'r', encoding='utf-8') as f:
                metadata = json.load(f)
            print(f"✅ Loaded metadata from {meta_path}")
        except Exception as e:
            print(f"⚠ Warning: Failed to load metadata file: {e}")
    return metadata


def resolve_cover_path(cover_path, content_path):
    """Resolves a cover path relative to the content file."""
    if not cover_path:
        return cover_path

    cover_path = urllib.parse.unquote(cover_path)
    if os.path.isabs(cover_path) and os.path.exists(cover_path):
        return cover_path

    base = os.path.dirname(os.path.abspath(content_path))
    potential_paths = [
        os.path.join(base, cover_path),
        os.path.join(base, cover_path.lstrip('/')),
        os.path.join(base, '..', cover_path),
        os.path.join(base, '..', cover_path.lstrip('/')),
    ]
    for path in potential_paths:
        if os.path.exists(path) and os.path.isfile(path):
            return os.path.abspath(path)

    norm_cover = cover_path.replace('\\', '/')
    search_dirs = [base, os.path.abspath(os.path.join(base, '..'))]
    for s_dir in search_dirs:
        if not os.path.isdir(s_dir):
            continue
        for root, dirs, files in os.walk(s_dir):
            dirs[:] = [dn for dn in dirs if dn not in ('venv', '.venv', '.git', '__pycache__', 'node_modules')]
            if os.path.basename(cover_path) in files:
                return os.path.join(root, os.path.basename(cover_path))
            for filename in files:
                full_file = os.path.join(root, filename).replace('\\', '/')
                if full_file.endswith(norm_cover):
                    return os.path.join(root, filename)
    return cover_path


def _strip_balanced_sections(html_content, keywords):
    """Remove top-level <section>...</section> blocks whose content matches any keyword."""
    if not html_content:
        return html_content
    lower = html_content.lower()
    result = []
    pos = 0
    while True:
        start = lower.find("<section", pos)
        if start == -1:
            result.append(html_content[pos:])
            break
        result.append(html_content[pos:start])
        depth = 0
        scan = start
        end = -1
        while scan < len(lower):
            next_open = lower.find("<section", scan)
            next_close = lower.find("</section>", scan)
            if next_close == -1:
                break
            if next_open != -1 and next_open < next_close:
                depth += 1
                scan = next_open + 8
            else:
                depth -= 1
                scan = next_close + 10
                if depth <= 0:
                    end = scan
                    break
        if end == -1:
            result.append(html_content[start:])
            break
        block = html_content[start:end]
        if not any(kw in block for kw in keywords):
            result.append(block)
        pos = end
    return "".join(result)


def sanitize_html_for_account(html_content, account_key=None, account_name=None):
    """Strip 弹壳呱呱-branded blocks when publishing to 弹壳百宝箱."""
    is_baibaoxiang = (account_key == "baibaoxiang") or (account_name == "弹壳百宝箱")
    if not is_baibaoxiang:
        return html_content

    # 1. Remove article-top banner paragraph (image carries 弹壳呱呱 branding)
    html_content = re.sub(
        r'<p\b[^>]*>\s*<img\b[^>]*(?:alt=["\']article-top["\']|article-top\.)[^>]*>\s*</p>\s*',
        '',
        html_content,
        flags=re.IGNORECASE,
    )
    # 2. Remove paragraphs mentioning 呱呱 / 弹壳呱呱
    html_content = re.sub(
        r'<p\b[^>]*>(?:(?!</p>).)*?(?:弹壳呱呱|呱呱)(?:(?!</p>).)*?</p>\s*',
        '',
        html_content,
        flags=re.DOTALL,
    )
    # 3. Remove 往期精彩推荐 and 弹壳呱呱 QR code <section> blocks
    html_content = _strip_balanced_sections(
        html_content,
        ["往期精彩推荐", "往期推荐", "弹壳呱呱", "wechat-qrcode", "扫码获取更多精彩"],
    )
    return html_content


def publish_draft(
    content_path,
    title=None,
    cover_path=None,
    author=None,
    appid=None,
    appsecret=None,
    cache_dir=None,
    force_new=False,
    client_cls=None,
    account_key=None,
    account_name=None,
    default_appid=None,
    default_author=None,
    author_override=None,
    write_snapshot=True,
):
    """
    Publishes or updates a WeChat draft from any compiled HTML file for a single account.
    Keeps the source _wechat.html intact (writes per-account CDN HTML snapshot instead).
    """
    if not content_path:
        raise ValueError("Path to the HTML content file is required.")
    if not os.path.exists(content_path):
        raise FileNotFoundError(f"Content file not found: {content_path}")
    if not appid or not appsecret:
        raise ValueError("WeChat credentials (appid + appsecret) are required.")

    cache_dir = cache_dir or os.path.dirname(os.path.abspath(content_path))
    os.makedirs(cache_dir, exist_ok=True)

    cache_file = os.path.join(cache_dir, '.wechat_image_cache.json')
    draft_cache_file = os.path.join(cache_dir, '.wechat_draft_cache.json')

    metadata = load_content_metadata(content_path)
    title = title or metadata.get('title')
    author = author or author_override or metadata.get('author') or default_author or "弹壳呱呱"
    cover_path = resolve_cover_path(cover_path or metadata.get('cover') or metadata.get('image'), content_path)

    if not title:
        raise ValueError("Article title is required. Provide via --title or sidecar .json.")
    if not cover_path or not os.path.exists(cover_path):
        raise FileNotFoundError(f"Cover image not found: {cover_path}")

    html_abs_path = os.path.abspath(content_path)
    draft_cache = load_draft_cache(draft_cache_file, appid=appid, default_appid=default_appid)
    cached_entry = draft_cache.get(html_abs_path)

    if not force_new and not cached_entry:
        target_name = os.path.basename(html_abs_path)
        for k, v in draft_cache.items():
            if os.path.basename(k) == target_name:
                cached_entry = v
                break

    existing_media_id = cached_html_hash = cached_cover_hash = None
    if not force_new and cached_entry:
        if isinstance(cached_entry, dict):
            existing_media_id = cached_entry.get("media_id")
            cached_html_hash = cached_entry.get("html_hash")
            cached_cover_hash = cached_entry.get("cover_hash")
        else:
            existing_media_id = cached_entry

    display_account = f"{account_name or account_key or 'default'} ({mask_appid(appid)})"
    print("\n" + "="*50)
    print("🚀 PRE-FLIGHT CHECK")
    print("="*50)
    print(f"Account: {display_account}")
    print(f"Title:   {title}")
    print(f"Author:  {author}")
    print(f"Cover:   {cover_path}")
    print(f"HTML:    {content_path}")
    if existing_media_id:
        print(f"Action:  Update existing draft (MediaID: {existing_media_id})")
    else:
        print("Action:  Create new draft")
    print("="*50)

    client_cls = client_cls or WeChatClient
    client = client_cls(appid, appsecret, cache_dir=cache_dir)
    cache = load_cache(cache_file, appid=appid, default_appid=default_appid)

    cover_md5 = get_file_md5(cover_path)
    if cover_md5 and cover_md5 in cache["thumb_materials"]:
        thumb_media_id = cache["thumb_materials"][cover_md5]
        print(f"⚡ Cover cache hit. MediaID: {thumb_media_id}")
    else:
        print(f"→ Uploading cover: {os.path.basename(cover_path)}...")
        thumb_media_id = client.upload_image(cover_path, is_thumb=True)
        print(f"✅ Cover uploaded. MediaID: {thumb_media_id}")
        if cover_md5:
            cache["thumb_materials"][cover_md5] = thumb_media_id
            save_cache(cache, cache_file, appid=appid, default_appid=default_appid)

    with open(content_path, 'r', encoding='utf-8') as f:
        html_content = f.read()

    sanitized = sanitize_html_for_account(html_content, account_key=account_key, account_name=account_name)
    if sanitized != html_content:
        print(f"🧹 Stripped 弹壳呱呱 branding blocks for target account [{account_name or account_key}].")
        html_content = sanitized

    print("→ Processing content images...")
    html_content = process_content_images(
        client, html_content,
        os.path.dirname(html_abs_path),
        cache, cache_file,
        appid=appid, default_appid=default_appid,
    )

    if write_snapshot:
        safe_key = _sanitize_key(account_key or mask_appid(appid))
        snapshot_path = os.path.join(cache_dir, f".wechat_published_{safe_key}.html")
        try:
            with open(snapshot_path, 'w', encoding='utf-8') as f:
                f.write(html_content)
            print(f"  ✅ Saved CDN HTML snapshot (source untouched): {snapshot_path}")
        except Exception as e:
            print(f"  ⚠ Could not save CDN HTML snapshot: {e}")

    current_html_hash = hashlib.md5(html_content.encode('utf-8')).hexdigest()
    current_cover_hash = cover_md5

    if (not force_new and existing_media_id
            and cached_html_hash == current_html_hash
            and cached_cover_hash == current_cover_hash):
        print("\n⚡ Draft is already up-to-date on WeChat!")
        print(f"Skipping draft update for '{title}' (MediaID: {existing_media_id})")
        print("="*40)
        return PublishResult(
            media_id=existing_media_id, action="skip", skipped=True,
            account_key=account_key, account_name=account_name, appid=appid,
        )

    digest = metadata.get('summary') or metadata.get('digest') or ""
    need_open_comment = metadata.get('need_open_comment', 1)
    only_fans_can_comment = metadata.get('only_fans_can_comment', 0)

    def save_current_draft(draft_media_id):
        draft_cache[html_abs_path] = {
            "media_id": draft_media_id,
            "html_hash": current_html_hash,
            "cover_hash": current_cover_hash
        }
        save_draft_cache(draft_cache, draft_cache_file, appid=appid, default_appid=default_appid)

    if existing_media_id:
        try:
            print(f"→ Updating draft '{title}' with MediaID: {existing_media_id}...")
            client.update_draft(
                media_id=existing_media_id, title=title,
                html_content=html_content, thumb_media_id=thumb_media_id,
                author=author, digest=digest,
                need_open_comment=need_open_comment,
                only_fans_can_comment=only_fans_can_comment
            )
            save_current_draft(existing_media_id)
            print("\n" + "="*40)
            print(f"🚀 DRAFT UPDATE SUCCESSFUL! [{account_name or account_key or 'default'}]")
            print(f"Draft MediaID: {existing_media_id}")
            print("="*40)
            print("您现在可以前往微信公众号后台‘草稿箱’查看。")
            return PublishResult(
                media_id=existing_media_id, action="update",
                account_key=account_key, account_name=account_name, appid=appid,
            )
        except Exception as e:
            print(f"\n⚠ Warning: Failed to update existing draft MediaID {existing_media_id} ({e}).")
            print(f"→ Falling back to create a new draft instead: '{title}'...")
    else:
        print(f"→ Creating draft: '{title}'...")

    draft_media_id = client.create_draft(
        title=title, html_content=html_content,
        thumb_media_id=thumb_media_id, author=author, digest=digest,
        need_open_comment=need_open_comment,
        only_fans_can_comment=only_fans_can_comment
    )
    save_current_draft(draft_media_id)

    print("\n" + "="*40)
    print(f"🚀 DRAFT CREATION SUCCESSFUL! [{account_name or account_key or 'default'}]")
    print(f"Draft MediaID: {draft_media_id}")
    print("="*40)
    print("您现在可以前往微信公众号后台‘草稿箱’查看。")
    return PublishResult(
        media_id=draft_media_id, action="create",
        account_key=account_key, account_name=account_name, appid=appid,
    )


# ─────────────────────────────── CLI entry point ─────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="wechat-publisher-skill: Multi-account publisher for WeChat 草稿箱",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python3 publish.py -c article_wechat.html
  python3 publish.py -c article_wechat.html --account 弹壳百宝箱
  python3 publish.py -c article_wechat.html --accounts guagua,baibaoxiang
  python3 publish.py -c article_wechat.html --all-accounts
  python3 publish.py --list-accounts
  python3 publish.py --test-config --all-accounts
        """
    )
    parser.add_argument("-c", "--content", help="Path to compiled _wechat.html")
    parser.add_argument("-t", "--title", help="Article title (auto-detected if missing)")
    parser.add_argument("--cover", help="Cover image path (auto-detected from sidecar .json)")
    parser.add_argument("-a", "--author", help="Author name (overrides metadata & account default)")
    parser.add_argument("--account", help="Target account key, name, alias, or AppID")
    parser.add_argument("--accounts", help="Comma-separated list of target accounts (e.g. guagua,baibaoxiang)")
    parser.add_argument("--all-accounts", action="store_true", help="Publish to or test all configured accounts")
    parser.add_argument("--list-accounts", action="store_true", help="List configured WeChat accounts and exit")
    parser.add_argument("--appid", help="WeChat AppID (overrides config)")
    parser.add_argument("--secret", help="WeChat AppSecret (overrides config)")
    parser.add_argument("--new", action="store_true", help="Force creating a new draft")
    parser.add_argument("--cache-dir", default=None, help="Cache directory (default: same as HTML)")
    parser.add_argument("--test-config", action="store_true", help="Test credentials and connection")

    args = parser.parse_args()
    config = load_config()

    if args.list_accounts:
        print_accounts_list(config)
        sys.exit(0)

    try:
        targets, default_appid = resolve_target_accounts(
            config,
            account=args.account,
            accounts_csv=args.accounts,
            all_accounts=args.all_accounts,
            cli_appid=args.appid,
            cli_secret=args.secret,
        )
    except ValueError as e:
        print(f"❌ Error: {e}")
        sys.exit(1)

    if args.test_config:
        if not targets:
            print("🔍 No credentials found. Initiating setup...")
            appid, appsecret = setup_interactive_config()
            if not appid or not appsecret:
                print("❌ Error: AppID and AppSecret are required.")
                sys.exit(1)
            targets = [AccountConfig(key="default", name="default", appid=appid, appsecret=appsecret, is_default=True)]

        all_ok = True
        for acc in targets:
            print("\n" + "="*50)
            print(f"🔍 TESTING WECHAT CONFIGURATION: {acc.name} ({acc.key}, {mask_appid(acc.appid)})")
            print("="*50)
            try:
                client = WeChatClient(acc.appid, acc.appsecret, cache_dir=args.cache_dir or ".")
                token = client.get_access_token(force_refresh=True)
                print("✅ CONNECTION SUCCESSFUL!")
                print(f"Access Token: {token[:10]}...{token[-10:]}")
            except Exception as e:
                print(f"❌ CONNECTION FAILED: {e}")
                all_ok = False
        sys.exit(0 if all_ok else 1)

    if not args.content:
        print("❌ Error: --content / -c is required.")
        parser.print_help()
        sys.exit(1)

    if not targets:
        appid, appsecret = setup_interactive_config()
        if not appid or not appsecret:
            print("❌ Error: WeChat credentials are required.")
            sys.exit(1)
        targets = [AccountConfig(key="default", name="default", appid=appid, appsecret=appsecret, is_default=True)]
        default_appid = appid

    results: List[PublishResult] = []
    for acc in targets:
        try:
            res = publish_draft(
                content_path=args.content,
                title=args.title,
                cover_path=args.cover,
                author=args.author,
                appid=acc.appid,
                appsecret=acc.appsecret,
                cache_dir=args.cache_dir,
                force_new=args.new,
                account_key=acc.key,
                account_name=acc.name,
                default_appid=default_appid,
                default_author=acc.default_author,
                author_override=acc.author_override,
            )
            results.append(res)
        except Exception as e:
            print(f"❌ Error publishing to {acc.name} ({acc.key}): {e}")
            results.append(PublishResult(
                action="error",
                account_key=acc.key,
                account_name=acc.name,
                appid=acc.appid,
                error=str(e),
            ))

    if len(results) > 1:
        print("\n" + "="*68)
        print("📋 MULTI-ACCOUNT PUBLISH SUMMARY")
        print("="*68)
        print(f"{'ACCOUNT':<16} {'APPID':<16} {'STATUS':<10} {'MEDIA_ID / ERROR'}")
        print("-"*68)
        for r in results:
            detail = r.error if r.action == "error" else (r.media_id or "-")
            print(f"{(r.account_name or r.account_key or '-'):<16} {mask_appid(r.appid):<16} {(r.action or '-'):<10} {detail}")
        print("="*68)

    if any(r.action == "error" for r in results):
        sys.exit(1)


if __name__ == "__main__":
    main()
