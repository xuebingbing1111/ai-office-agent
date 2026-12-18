# -*- coding: utf-8 -*-
"""README 演示截图脚本：打开真实会话，截取聊天渲染、执行时间线、交付成果等区域。"""
from playwright.sync_api import sync_playwright

BASE = "http://localhost:5174"
OUT = "docs/images"

def main():
    import os
    os.makedirs(OUT, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="msedge")
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
        page.goto(BASE)
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(1000)
        # 全局概览：打开唯一会话
        page.locator(".conversation-open").first.click()
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(1200)
        page.screenshot(path=f"{OUT}/01_workspace.png")
        # 聊天区顶部（markdown 渲染开头）
        page.screenshot(path=f"{OUT}/02_chat_top.png", clip={"x": 320, "y": 68, "width": 780, "height": 832})
        # 聊天区滚动到中部（报告正文渲染）
        page.locator(".messages").evaluate("el => el.scrollTop = el.scrollHeight * 0.35")
        page.wait_for_timeout(400)
        page.screenshot(path=f"{OUT}/03_chat_report.png", clip={"x": 320, "y": 68, "width": 780, "height": 832})
        # 聊天区底部（输入框 + composer）
        page.locator(".messages").evaluate("el => el.scrollTop = el.scrollHeight")
        page.wait_for_timeout(400)
        page.screenshot(path=f"{OUT}/04_composer.png", clip={"x": 320, "y": 68, "width": 780, "height": 832})
        # 右栏：执行时间线 + 交付成果
        page.screenshot(path=f"{OUT}/05_activity.png", clip={"x": 1120, "y": 68, "width": 320, "height": 832})
        browser.close()
        print("README screenshots saved to", OUT)

if __name__ == "__main__":
    main()
