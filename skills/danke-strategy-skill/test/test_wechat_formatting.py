#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit tests for WeChat formatting fixes (Emoji Paragraph list conversion & strong nowrap) in danke-strategy-skill
"""

import unittest
from bs4 import BeautifulSoup
from engine.compiler import convert_to_wechat_html


class TestWeChatFormatting(unittest.TestCase):

    def setUp(self):
        self.project_config = {
            "title": "测试文章",
            "author": "弹壳呱呱"
        }

    def test_list_converted_to_emoji_paragraphs(self):
        """Test that <ul>/<li> lists are converted into clean <p> paragraphs without <ul> or <li> tags."""
        md = """
## 测试列表

- **大佬指导**：专属微信群技术支持
- **顶级战力**：人均攻击力 180万

#### 要求：
- 月矿积分 2200分
"""
        html, _ = convert_to_wechat_html(md, self.project_config)
        soup = BeautifulSoup(html, 'html.parser')
        
        self.assertEqual(len(soup.find_all('ul')), 0, "No <ul> tags should remain in compiled HTML")
        self.assertEqual(len(soup.find_all('li')), 0, "No <li> tags should remain in compiled HTML")
        
        paragraphs = soup.find_all('p')
        self.assertTrue(len(paragraphs) >= 3, "List items should be converted to <p> elements")
        
        text_content = "".join([p.get_text() for p in paragraphs])
        self.assertIn("🔹", text_content)
        self.assertIn("大佬指导", text_content)

    def test_strong_tag_bold_and_nowrap(self):
        """Test that <strong> tags retain bold styling and apply white-space: nowrap."""
        md = "测试 **高额远征奖励**：远征难度 15"
        html, _ = convert_to_wechat_html(md, self.project_config)
        soup = BeautifulSoup(html, 'html.parser')
        
        strong = soup.find('strong')
        self.assertIsNotNone(strong, "strong element should exist")
        style = strong.get('style', '')
        self.assertIn("white-space: nowrap", style)

    def test_colon_moved_inside_strong(self):
        """Test that colons after bold text are moved inside strong tags to prevent awkward line breaks."""
        md = "* **主会**：死亡圣器（ID：33352）"
        html, _ = convert_to_wechat_html(md, self.project_config)
        soup = BeautifulSoup(html, 'html.parser')
        
        strongs = soup.find_all('strong')
        self.assertTrue(len(strongs) >= 1)
        strong_texts = [s.get_text() for s in strongs]
        self.assertTrue(any("主会：" in text or "主会:" in text for text in strong_texts),
                        f"Expected colon inside strong tag, got strong texts: {strong_texts}")

    def test_list_item_with_leading_icon_omits_bullet(self):
        """Test that list items starting with an inline icon image do not get a '🔹 ' bullet prefix."""
        md = """
- ![神秘商人](https://example.com/worm.png){type=icon}神秘商人：离本轮结束还剩 1 天
- 普通列表项：应该保留蓝点
"""
        html, _ = convert_to_wechat_html(md, self.project_config)
        soup = BeautifulSoup(html, 'html.parser')
        paragraphs = [p for p in soup.find_all('p') if p.get_text(strip=True)]
        self.assertEqual(len(paragraphs), 2)
        self.assertNotIn("🔹", paragraphs[0].get_text())
        self.assertIn("神秘商人", paragraphs[0].get_text())
        self.assertIn("🔹", paragraphs[1].get_text())

    def test_list_bullet_false_in_frontmatter_omits_bullet(self):
        """Test that setting list_bullet: false in frontmatter omits '🔹 ' for all list items."""
        md = """---
title: "【弹壳日历】测试"
list_bullet: false
---

- 神秘商人：离本轮结束还剩 1 天
- 试炼之路：今天是结算日！
"""
        html, _ = convert_to_wechat_html(md, self.project_config)
        soup = BeautifulSoup(html, 'html.parser')
        text_content = "".join(p.get_text() for p in soup.find_all('p'))
        self.assertNotIn("🔹", text_content)
        self.assertIn("神秘商人", text_content)
        self.assertIn("试炼之路", text_content)


if __name__ == '__main__':
    unittest.main()
