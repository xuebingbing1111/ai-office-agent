# -*- coding: utf-8 -*-
"""截图侦察脚本：打开首页与提交任务后的界面，输出当前视觉状态供设计评审。"""
import sys
from playwright.sync_api import sync_playwright

BASE = "http://localhost:5174"  # dev server 端口；5173 被占用时 vite 会顺延

def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel="msedge")  # 用系统 Edge，免去 Chromium 下载
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(BASE)
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(800)
        # 首屏：空状态/历史会话
        page.screenshot(path="shots/01_home.png", full_page=False)
        # 若有历史会话则打开第一条，看有数据的状态
        convs = page.locator(".conversation")
        if convs.count() > 0:
            convs.first.click()
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(1500)
            page.screenshot(path="shots/02_conversation.png", full_page=False)
            # 滚动聊天到底部看 composer 与审批区
            page.locator(".messages").evaluate("el => el.scrollTop = el.scrollHeight")
            page.wait_for_timeout(400)
            page.screenshot(path="shots/03_bottom.png", full_page=False)
        # 整页长截图，确认是否有页面级滚动问题
        page.screenshot(path="shots/04_full.png", full_page=True)
        browser.close()
        print("screens saved")

if __name__ == "__main__":
    sys.exit(main())
