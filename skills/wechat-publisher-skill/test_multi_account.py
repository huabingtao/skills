# -*- coding: utf-8 -*-
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

SCRIPTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import publish
from wechat_api import WeChatClient


SAMPLE_V2_CONFIG = {
    "version": 2,
    "default_account": "guagua",
    "accounts": {
        "guagua": {
            "name": "弹壳呱呱",
            "aliases": ["弹壳呱呱", "guagua", "订阅号"],
            "type": "subscription",
            "appid": "wx_appid_guagua_0001",
            "appsecret": "secret_guagua",
            "default_author": "弹壳呱呱",
        },
        "baibaoxiang": {
            "name": "弹壳百宝箱",
            "aliases": ["弹壳百宝箱", "百宝箱", "baibaoxiang", "服务号"],
            "type": "service",
            "appid": "wx_appid_baibaoxiang_0002",
            "appsecret": "secret_baibaoxiang",
            "default_author": "弹壳百宝箱",
            "author_override": "弹壳百宝箱",
        },
    },
}


class TestMultiAccountConfigResolution(unittest.TestCase):
    def test_default_account_resolution(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WECHAT_APPID", None)
            os.environ.pop("WECHAT_APPSECRET", None)
            targets, default_appid = publish.resolve_target_accounts(SAMPLE_V2_CONFIG)
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0].key, "guagua")
        self.assertEqual(default_appid, "wx_appid_guagua_0001")

    def test_select_by_chinese_name_alias_and_appid(self):
        for query in ["弹壳百宝箱", "百宝箱", "baibaoxiang", "服务号", "wx_appid_baibaoxiang_0002"]:
            targets, _ = publish.resolve_target_accounts(SAMPLE_V2_CONFIG, account=query)
            self.assertEqual(len(targets), 1)
            self.assertEqual(targets[0].key, "baibaoxiang")

    def test_select_multiple_and_deduplicate(self):
        targets, _ = publish.resolve_target_accounts(
            SAMPLE_V2_CONFIG, accounts_csv="guagua, 弹壳百宝箱, 百宝箱"
        )
        self.assertEqual([t.key for t in targets], ["guagua", "baibaoxiang"])

    def test_select_all_accounts(self):
        targets, _ = publish.resolve_target_accounts(SAMPLE_V2_CONFIG, all_accounts=True)
        self.assertEqual([t.key for t in targets], ["guagua", "baibaoxiang"])

    def test_unknown_account_raises(self):
        with self.assertRaises(ValueError) as ctx:
            publish.resolve_target_accounts(SAMPLE_V2_CONFIG, account="不存在的号")
        self.assertIn("弹壳百宝箱", str(ctx.exception))

    def test_legacy_v1_config_compatible(self):
        legacy = {"appid": "wx_legacy_0001", "appsecret": "secret_legacy"}
        targets, default_appid = publish.resolve_target_accounts(legacy)
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0].appid, "wx_legacy_0001")
        self.assertEqual(default_appid, "wx_legacy_0001")


class TestMultiAccountTokenCacheIsolation(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="wechat_token_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    @patch("wechat_api.requests.get")
    def test_token_cache_isolated_by_appid(self, mock_get):
        def fake_get(url, params=None, **kwargs):
            resp = MagicMock()
            resp.json.return_value = {
                "access_token": f"token_for_{params['appid']}",
                "expires_in": 7200,
            }
            return resp

        mock_get.side_effect = fake_get

        c1 = WeChatClient("wx_a", "sec_a", cache_dir=self.tmp_dir)
        c2 = WeChatClient("wx_b", "sec_b", cache_dir=self.tmp_dir)

        t1 = c1.get_access_token()
        t2 = c2.get_access_token()
        self.assertEqual(t1, "token_for_wx_a")
        self.assertEqual(t2, "token_for_wx_b")
        self.assertEqual(mock_get.call_count, 2)

        # Fresh instances should hit respective per-appid cached tokens without network calls
        c1_new = WeChatClient("wx_a", "sec_a", cache_dir=self.tmp_dir)
        c2_new = WeChatClient("wx_b", "sec_b", cache_dir=self.tmp_dir)
        self.assertEqual(c1_new.get_access_token(), "token_for_wx_a")
        self.assertEqual(c2_new.get_access_token(), "token_for_wx_b")
        self.assertEqual(mock_get.call_count, 2)

    @patch("wechat_api.requests.get")
    def test_legacy_flat_token_cache_ignored_safely(self, mock_get):
        cache_path = os.path.join(self.tmp_dir, ".wechat_token_cache.json")
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump({"access_token": "old_flat_token", "expires_at": time.time() + 3600}, f)

        resp = MagicMock()
        resp.json.return_value = {"access_token": "fresh_token_b", "expires_in": 7200}
        mock_get.return_value = resp

        c = WeChatClient("wx_b", "sec_b", cache_dir=self.tmp_dir)
        self.assertEqual(c.get_access_token(), "fresh_token_b")


class TestMultiAccountPublishAndCacheIsolation(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="wechat_pub_test_")
        self.global_cache = os.path.join(self.tmp_dir, "global_image_cache.json")
        self.cover_path = os.path.join(self.tmp_dir, "cover.png")
        self.body_img = os.path.join(self.tmp_dir, "body.png")
        self.html_path = os.path.join(self.tmp_dir, "article_stage3_wechat.html")
        self.meta_path = os.path.join(self.tmp_dir, "article_stage3_wechat.json")

        with open(self.cover_path, "wb") as f:
            f.write(b"fake-cover-bytes")
        with open(self.body_img, "wb") as f:
            f.write(b"fake-body-image-bytes")
        with open(self.html_path, "w", encoding="utf-8") as f:
            f.write('<p>Hello</p><img src="./body.png" />')
        with open(self.meta_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "title": "测试多账号文章",
                    "author": "弹壳呱呱",
                    "cover": "./cover.png",
                    "summary": "摘要内容",
                },
                f,
                ensure_ascii=False,
            )

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_legacy_caches_migrate_only_to_default_account(self):
        # Seed legacy flat global cache & draft cache belonging to default account
        cover_md5 = publish.get_file_md5(self.cover_path)
        body_md5 = publish.get_file_md5(self.body_img)
        with open(self.global_cache, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "content_images": {body_md5: "http://mmbiz.qpic.cn/guagua_legacy_body"},
                    "thumb_materials": {cover_md5: "thumb_guagua_legacy"},
                },
                f,
            )
        draft_cache_file = os.path.join(self.tmp_dir, ".wechat_draft_cache.json")
        with open(draft_cache_file, "w", encoding="utf-8") as f:
            json.dump({os.path.abspath(self.html_path): {"media_id": "draft_guagua_legacy"}}, f)

        with patch.object(publish, "GLOBAL_CACHE_FILE", self.global_cache):
            guagua_img_cache = publish.load_cache(
                os.path.join(self.tmp_dir, ".wechat_image_cache.json"),
                appid="wx_appid_guagua_0001",
                default_appid="wx_appid_guagua_0001",
            )
            bbx_img_cache = publish.load_cache(
                os.path.join(self.tmp_dir, ".wechat_image_cache.json"),
                appid="wx_appid_baibaoxiang_0002",
                default_appid="wx_appid_guagua_0001",
            )
            guagua_draft_cache = publish.load_draft_cache(
                draft_cache_file,
                appid="wx_appid_guagua_0001",
                default_appid="wx_appid_guagua_0001",
            )
            bbx_draft_cache = publish.load_draft_cache(
                draft_cache_file,
                appid="wx_appid_baibaoxiang_0002",
                default_appid="wx_appid_guagua_0001",
            )

        self.assertEqual(guagua_img_cache["thumb_materials"][cover_md5], "thumb_guagua_legacy")
        self.assertEqual(bbx_img_cache["thumb_materials"], {})
        self.assertEqual(bbx_img_cache["content_images"], {})
        self.assertIn(os.path.abspath(self.html_path), guagua_draft_cache)
        self.assertEqual(bbx_draft_cache, {})

    def test_sequential_multi_account_publish_preserves_source_html_and_isolates_state(self):
        created_clients = {}

        class FakeClient:
            def __init__(self, appid, appsecret, cache_dir="."):
                self.appid = appid
                self.upload_image = MagicMock(return_value=f"thumb_{appid}")
                self.upload_content_image = MagicMock(return_value=f"http://mmbiz.qpic.cn/{appid}/body.png")
                self.create_draft = MagicMock(return_value=f"draft_{appid}")
                self.update_draft = MagicMock()
                created_clients.setdefault(appid, []).append(self)

        with patch.object(publish, "GLOBAL_CACHE_FILE", self.global_cache):
            # 1. Publish to guagua
            res1 = publish.publish_draft(
                content_path=self.html_path,
                appid="wx_appid_guagua_0001",
                appsecret="secret_guagua",
                cache_dir=self.tmp_dir,
                client_cls=FakeClient,
                account_key="guagua",
                account_name="弹壳呱呱",
                default_appid="wx_appid_guagua_0001",
                default_author="弹壳呱呱",
            )
            # 2. Publish SAME source HTML to baibaoxiang
            res2 = publish.publish_draft(
                content_path=self.html_path,
                appid="wx_appid_baibaoxiang_0002",
                appsecret="secret_baibaoxiang",
                cache_dir=self.tmp_dir,
                client_cls=FakeClient,
                account_key="baibaoxiang",
                account_name="弹壳百宝箱",
                default_appid="wx_appid_guagua_0001",
                default_author="弹壳百宝箱",
                author_override="弹壳百宝箱",
            )
            # 3. Re-publish to baibaoxiang -> should skip
            res3 = publish.publish_draft(
                content_path=self.html_path,
                appid="wx_appid_baibaoxiang_0002",
                appsecret="secret_baibaoxiang",
                cache_dir=self.tmp_dir,
                client_cls=FakeClient,
                account_key="baibaoxiang",
                account_name="弹壳百宝箱",
                default_appid="wx_appid_guagua_0001",
                default_author="弹壳百宝箱",
                author_override="弹壳百宝箱",
            )

        self.assertEqual(res1.action, "create")
        self.assertEqual(res1.media_id, "draft_wx_appid_guagua_0001")
        self.assertEqual(res2.action, "create")
        self.assertEqual(res2.media_id, "draft_wx_appid_baibaoxiang_0002")
        self.assertEqual(res3.action, "skip")
        self.assertTrue(res3.skipped)

        # Source HTML must remain untouched with local path
        with open(self.html_path, "r", encoding="utf-8") as f:
            self.assertIn('./body.png', f.read())

        # Per-account snapshots should exist with respective CDN URLs
        with open(os.path.join(self.tmp_dir, ".wechat_published_guagua.html"), "r", encoding="utf-8") as f:
            self.assertIn("http://mmbiz.qpic.cn/wx_appid_guagua_0001/body.png", f.read())
        with open(os.path.join(self.tmp_dir, ".wechat_published_baibaoxiang.html"), "r", encoding="utf-8") as f:
            self.assertIn("http://mmbiz.qpic.cn/wx_appid_baibaoxiang_0002/body.png", f.read())

        # Verify author_override applied to baibaoxiang while guagua kept metadata author
        c_guagua = created_clients["wx_appid_guagua_0001"][0]
        c_bbx = created_clients["wx_appid_baibaoxiang_0002"][0]
        c_bbx_skip = created_clients["wx_appid_baibaoxiang_0002"][1]
        self.assertEqual(c_guagua.create_draft.call_args.kwargs["author"], "弹壳呱呱")
        self.assertEqual(c_bbx.create_draft.call_args.kwargs["author"], "弹壳百宝箱")
        c_bbx_skip.create_draft.assert_not_called()
        c_bbx_skip.update_draft.assert_not_called()


if __name__ == "__main__":
    unittest.main()
